import json
import os
import socket
import threading
import time
from datetime import datetime

from kubernetes import client, config
from kubernetes.client.rest import ApiException


# ============================================================
# CONFIGURATION
# ============================================================

WATCHDOG_HOST = os.getenv(
    "WATCHDOG_HOST",
    "0.0.0.0"
)

WATCHDOG_PORT = int(
    os.getenv(
        "HEARTBEAT_PORT",
        "9999"
    )
)

HEARTBEAT_TIMEOUT = float(
    os.getenv(
        "HEARTBEAT_TIMEOUT",
        "1.0"
    )
)

CHECK_INTERVAL = float(
    os.getenv(
        "WATCHDOG_CHECK_INTERVAL",
        "0.05"
    )
)

NAMESPACE = os.getenv(
    "WATCHDOG_NAMESPACE",
    "sdv-stf"
)

WORKLOAD_LABEL = os.getenv(
    "WORKLOAD_LABEL",
    "app=sdv-workload"
)


# ============================================================
# RECOVERY MODE
# ============================================================

# Eksperimen 3:
#   RECOVERY_MODE=delete
#
# Eksperimen 4:
#   RECOVERY_MODE=warm-standby

RECOVERY_MODE = os.getenv(
    "RECOVERY_MODE",
    "delete"
).lower()


# ============================================================
# WARM STANDBY CONFIG
# ============================================================

WARM_STANDBY_SERVICE = os.getenv(
    "WARM_STANDBY_SERVICE",
    "sdv-workload"
)

STANDBY_LABEL_SELECTOR = os.getenv(
    "STANDBY_LABEL_SELECTOR",
    "app=sdv-workload,failover-state=standby"
)

STANDBY_NODE = os.getenv(
    "STANDBY_NODE",
    "k3d-sdv-cluster-agent-2"
)


# ============================================================
# WORKER -> KUBERNETES NODE MAPPING
# ============================================================

WORKER_NODE_MAP = {
    "worker-1": os.getenv(
        "WORKER_1_NODE",
        "k3d-sdv-cluster-agent-0"
    ),

    "worker-2": os.getenv(
        "WORKER_2_NODE",
        "k3d-sdv-cluster-agent-1"
    ),

    "worker-3": os.getenv(
        "WORKER_3_NODE",
        "k3d-sdv-cluster-agent-2"
    )
}


# ============================================================
# GLOBAL STATE
# ============================================================

workers = {}

workers_lock = threading.Lock()

core_api = None


# ============================================================
# UTILITY
# ============================================================

def timestamp():
    """
    Timestamp hanya untuk human-readable log.

    Timeout measurement menggunakan monotonic clock
    supaya tidak terpengaruh perubahan system clock.
    """

    return (
        datetime
        .now()
        .astimezone()
        .isoformat(
            timespec="milliseconds"
        )
    )


# ============================================================
# KUBERNETES CLIENT
# ============================================================

def initialize_kubernetes():
    """
    Normalnya Watchdog berjalan sebagai Pod di dalam K3s,
    sehingga memakai in-cluster configuration.

    Local kubeconfig dipakai sebagai fallback untuk debugging.
    """

    global core_api

    try:

        config.load_incluster_config()

        print(
            "[K8S] Loaded in-cluster configuration",
            flush=True
        )

    except config.ConfigException:

        print(
            "[K8S] In-cluster config unavailable",
            flush=True
        )

        print(
            "[K8S] Trying local kubeconfig...",
            flush=True
        )

        config.load_kube_config()

    core_api = client.CoreV1Api()

    print(
        "[K8S] Kubernetes client initialized",
        flush=True
    )


# ============================================================
# POD READY CHECK
# ============================================================

def pod_is_ready(pod):
    """
    Return True jika Kubernetes Pod memiliki
    Ready=True.
    """

    conditions = (
        pod.status.conditions
        or []
    )

    for condition in conditions:

        if (
            condition.type == "Ready"
            and
            condition.status == "True"
        ):
            return True

    return False


# ============================================================
# EXPERIMENT 3
# STF - DELETE / RECREATE
# ============================================================

def find_workload_on_node(node_name):
    """
    Cari sdv-workload yang berada pada worker/node
    yang gagal.
    """

    pods = core_api.list_namespaced_pod(
        namespace=NAMESPACE,
        label_selector=WORKLOAD_LABEL
    )

    result = []

    for pod in pods.items:

        if (
            pod.spec.node_name
            == node_name
        ):
            result.append(
                pod
            )

    return result


def delete_failed_workload(worker_id):
    """
    Recovery untuk Eksperimen 3.

    Heartbeat hilang
        ->
    Watchdog force-delete Pod lama
        ->
    Kubernetes Deployment/ReplicaSet
    membuat replacement Pod.
    """

    node_name = (
        WORKER_NODE_MAP
        .get(worker_id)
    )

    if node_name is None:

        print(
            f"[RECOVERY ERROR] "
            f"No Kubernetes node mapping "
            f"for {worker_id}",
            flush=True
        )

        return False

    print(
        f"[RECOVERY] Recovery requested "
        f"for {worker_id}",
        flush=True
    )

    print(
        f"[RECOVERY] Failed node: "
        f"{node_name}",
        flush=True
    )

    try:

        pods = find_workload_on_node(
            node_name
        )

        if not pods:

            print(
                "[RECOVERY] "
                "No workload Pod found "
                f"on {node_name}",
                flush=True
            )

            return False

        deleted = False

        for pod in pods:

            pod_name = (
                pod.metadata.name
            )

            print(
                f"[RECOVERY] "
                f"Force deleting Pod: "
                f"{pod_name}",
                flush=True
            )

            delete_options = (
                client.V1DeleteOptions(
                    grace_period_seconds=0
                )
            )

            core_api.delete_namespaced_pod(
                name=pod_name,
                namespace=NAMESPACE,
                body=delete_options,
                grace_period_seconds=0
            )

            print(
                f"[RECOVERY] "
                f"Delete request sent "
                f"for {pod_name}",
                flush=True
            )

            deleted = True

        return deleted

    except ApiException as error:

        print(
            f"[RECOVERY ERROR] "
            f"Kubernetes API: "
            f"{error.status} "
            f"{error.reason}",
            flush=True
        )

        print(
            str(error),
            flush=True
        )

        return False

    except Exception as error:

        print(
            f"[RECOVERY ERROR] "
            f"{type(error).__name__}: "
            f"{error}",
            flush=True
        )

        return False


# ============================================================
# EXPERIMENT 4
# STF + WARM STANDBY
# ============================================================

def find_ready_standby():
    """
    Cari standby Pod yang SUDAH Running dan Ready.

    Untuk project ini standby normalnya berada
    di Worker 3 / agent-2.
    """

    pods = core_api.list_namespaced_pod(
        namespace=NAMESPACE,
        label_selector=STANDBY_LABEL_SELECTOR
    )

    for pod in pods.items:

        if not pod_is_ready(
            pod
        ):
            continue

        # Jika STANDBY_NODE dikonfigurasi,
        # prioritaskan standby pada node tersebut.
        if (
            STANDBY_NODE
            and
            pod.spec.node_name
            != STANDBY_NODE
        ):
            continue

        return pod

    return None


def activate_warm_standby(worker_id):
    """
    Recovery Eksperimen 4.

    Tidak membuat Pod baru.

    Watchdog hanya mengubah Service:

        failover-state=active

    menjadi:

        failover-state=standby

    sehingga traffic langsung diarahkan ke
    standby Pod yang telah Running sebelumnya.
    """

    print()
    print(
        f"[WARM] Emergency failover "
        f"for {worker_id}",
        flush=True
    )

    try:

        standby_pod = (
            find_ready_standby()
        )

        if standby_pod is None:

            print(
                "[WARM ERROR] "
                "No Ready standby Pod found",
                flush=True
            )

            return False

        standby_name = (
            standby_pod
            .metadata
            .name
        )

        standby_node = (
            standby_pod
            .spec
            .node_name
        )

        print(
            f"[WARM] Standby ready: "
            f"{standby_name}",
            flush=True
        )

        print(
            f"[WARM] Standby node: "
            f"{standby_node}",
            flush=True
        )

        # ----------------------------------------------------
        # SWITCH SERVICE
        # ----------------------------------------------------

        patch_body = {
            "spec": {
                "selector": {
                    "app":
                        "sdv-workload",

                    "failover-state":
                        "standby"
                }
            }
        }

        print(
            "[WARM] Switching Service "
            "selector: active -> standby",
            flush=True
        )

        core_api.patch_namespaced_service(
            name=WARM_STANDBY_SERVICE,
            namespace=NAMESPACE,
            body=patch_body
        )

        print(
            "[WARM] Service switched "
            "to standby",
            flush=True
        )

        # ----------------------------------------------------
        # VERIFY SERVICE SELECTOR
        # ----------------------------------------------------

        service = (
            core_api
            .read_namespaced_service(
                name=WARM_STANDBY_SERVICE,
                namespace=NAMESPACE
            )
        )

        selector = (
            service.spec.selector
            or {}
        )

        if (
            selector.get(
                "failover-state"
            )
            != "standby"
        ):

            print(
                "[WARM ERROR] "
                "Service selector verification failed",
                flush=True
            )

            return False

        print(
            "[WARM] Service selector verified",
            flush=True
        )

        print(
            "[WARM] Warm standby "
            "activation complete",
            flush=True
        )

        return True

    except ApiException as error:

        print(
            f"[WARM ERROR] "
            f"Kubernetes API: "
            f"{error.status} "
            f"{error.reason}",
            flush=True
        )

        print(
            str(error),
            flush=True
        )

        return False

    except Exception as error:

        print(
            f"[WARM ERROR] "
            f"{type(error).__name__}: "
            f"{error}",
            flush=True
        )

        return False


# ============================================================
# RECOVERY DISPATCHER
# ============================================================

def trigger_recovery(worker_id):
    """
    Pilih mekanisme recovery berdasarkan
    RECOVERY_MODE.

    delete:
        Eksperimen 3 STF

    warm-standby:
        Eksperimen 4 STF + Warm Standby
    """

    print(
        f"[RECOVERY MODE] {RECOVERY_MODE}",
        flush=True
    )

    if (
        RECOVERY_MODE
        == "warm-standby"
    ):

        return activate_warm_standby(
            worker_id
        )

    if (
        RECOVERY_MODE
        == "delete"
    ):

        return delete_failed_workload(
            worker_id
        )

    print(
        f"[RECOVERY ERROR] "
        f"Unknown RECOVERY_MODE="
        f"{RECOVERY_MODE}",
        flush=True
    )

    return False


# ============================================================
# HEARTBEAT PROCESSING
# ============================================================

def process_heartbeat(
    data,
    address
):
    """
    Terima heartbeat UDP dari Heartbeat Publisher.
    """

    try:

        message = json.loads(
            data.decode(
                "utf-8"
            )
        )

    except (
        UnicodeDecodeError,
        json.JSONDecodeError
    ) as error:

        print(
            f"[INVALID] "
            f"Bad heartbeat from "
            f"{address}: "
            f"{error}",
            flush=True
        )

        return

    worker_id = (
        message.get(
            "worker_id"
        )
    )

    if not worker_id:

        print(
            "[INVALID] "
            "Heartbeat missing worker_id",
            flush=True
        )

        return

    sequence = (
        message.get(
            "sequence"
        )
    )

    simulation_time = (
        message.get(
            "simulation_time"
        )
    )

    vehicle_id = (
        message.get(
            "vehicle_id"
        )
    )

    now_monotonic = (
        time.monotonic()
    )

    now_ns = (
        time.monotonic_ns()
    )

    with workers_lock:

        # ----------------------------------------------------
        # FIRST HEARTBEAT
        # ----------------------------------------------------

        if (
            worker_id
            not in workers
        ):

            workers[
                worker_id
            ] = {
                "last_seen":
                    now_monotonic,

                "last_seen_ns":
                    now_ns,

                "sequence":
                    sequence,

                "simulation_time":
                    simulation_time,

                "vehicle_id":
                    vehicle_id,

                "status":
                    "ALIVE",

                "failure_count":
                    0,

                "recovery_triggered":
                    False
            }

            print(
                f"[REGISTERED] "
                f"{worker_id} "
                f"from "
                f"{address[0]}",
                flush=True
            )

        else:

            worker = (
                workers[
                    worker_id
                ]
            )

            previous_status = (
                worker[
                    "status"
                ]
            )

            worker[
                "last_seen"
            ] = now_monotonic

            worker[
                "last_seen_ns"
            ] = now_ns

            worker[
                "sequence"
            ] = sequence

            worker[
                "simulation_time"
            ] = simulation_time

            worker[
                "vehicle_id"
            ] = vehicle_id

            # ------------------------------------------------
            # WORKER COMES BACK
            # ------------------------------------------------

            if (
                previous_status
                == "FAILED"
            ):

                worker[
                    "status"
                ] = "ALIVE"

                worker[
                    "recovery_triggered"
                ] = False

                print(
                    f"[RECOVERED] "
                    f"{worker_id} "
                    f"heartbeat restored",
                    flush=True
                )

            else:

                worker[
                    "status"
                ] = "ALIVE"

        # ----------------------------------------------------
        # REDUCE LOG SPAM
        # ----------------------------------------------------

        if (
            isinstance(
                sequence,
                int
            )
            and
            sequence % 30 == 0
        ):

            print(
                f"[ALIVE] "
                f"{worker_id} "
                f"seq={sequence} "
                f"sim_time="
                f"{simulation_time}",
                flush=True
            )


# ============================================================
# WATCHDOG MONITOR
# ============================================================

def monitor_workers():
    """
    Monitor heartbeat timeout.

    Recovery hanya dipicu satu kali ketika:
        ALIVE -> FAILED
    """

    while True:

        now = (
            time.monotonic()
        )

        failed_workers = []

        with workers_lock:

            for (
                worker_id,
                worker
            ) in workers.items():

                elapsed = (
                    now
                    - worker[
                        "last_seen"
                    ]
                )

                if (
                    worker[
                        "status"
                    ]
                    == "ALIVE"
                    and
                    elapsed
                    > HEARTBEAT_TIMEOUT
                ):

                    worker[
                        "status"
                    ] = "FAILED"

                    worker[
                        "failure_count"
                    ] += 1

                    if not worker.get(
                        "recovery_triggered",
                        False
                    ):

                        worker[
                            "recovery_triggered"
                        ] = True

                        failed_workers.append(
                            (
                                worker_id,
                                elapsed,
                                worker[
                                    "failure_count"
                                ]
                            )
                        )

        # Recovery dilakukan di luar lock.
        for (
            worker_id,
            elapsed,
            failure_count
        ) in failed_workers:

            print()
            print(
                "=" * 60,
                flush=True
            )

            print(
                f"[FAILURE] "
                f"{worker_id} FAILED",
                flush=True
            )

            print(
                f"[FAILURE] "
                f"Heartbeat missing for "
                f"{elapsed:.3f} s",
                flush=True
            )

            print(
                f"[FAILURE] "
                f"Count="
                f"{failure_count}",
                flush=True
            )

            print(
                f"[FAILURE] "
                f"Timestamp="
                f"{timestamp()}",
                flush=True
            )

            success = (
                trigger_recovery(
                    worker_id
                )
            )

            if success:

                print(
                    "[RECOVERY] "
                    "Recovery action successful",
                    flush=True
                )

            else:

                print(
                    "[RECOVERY] "
                    "Recovery action failed",
                    flush=True
                )

            print(
                "=" * 60,
                flush=True
            )

        time.sleep(
            CHECK_INTERVAL
        )


# ============================================================
# UDP SERVER
# ============================================================

def start_udp_server():
    """
    UDP heartbeat receiver.
    """

    sock = socket.socket(
        socket.AF_INET,
        socket.SOCK_DGRAM
    )

    sock.setsockopt(
        socket.SOL_SOCKET,
        socket.SO_REUSEADDR,
        1
    )

    sock.bind(
        (
            WATCHDOG_HOST,
            WATCHDOG_PORT
        )
    )

    print()
    print(
        "=" * 60,
        flush=True
    )

    print(
        "SDV FAIL-OPERATIONAL WATCHDOG",
        flush=True
    )

    print(
        "=" * 60,
        flush=True
    )

    print(
        f"Listening       : "
        f"{WATCHDOG_HOST}:"
        f"{WATCHDOG_PORT}/UDP",
        flush=True
    )

    print(
        f"Timeout         : "
        f"{HEARTBEAT_TIMEOUT} s",
        flush=True
    )

    print(
        f"Check interval  : "
        f"{CHECK_INTERVAL} s",
        flush=True
    )

    print(
        f"Namespace       : "
        f"{NAMESPACE}",
        flush=True
    )

    print(
        f"Recovery mode   : "
        f"{RECOVERY_MODE}",
        flush=True
    )

    if (
        RECOVERY_MODE
        == "warm-standby"
    ):

        print(
            f"Standby selector: "
            f"{STANDBY_LABEL_SELECTOR}",
            flush=True
        )

        print(
            f"Standby node    : "
            f"{STANDBY_NODE}",
            flush=True
        )

    print(
        "=" * 60,
        flush=True
    )

    while True:

        try:

            data, address = (
                sock.recvfrom(
                    65535
                )
            )

            process_heartbeat(
                data,
                address
            )

        except KeyboardInterrupt:

            print(
                "\n[STOP] Watchdog stopped",
                flush=True
            )

            break

        except Exception as error:

            print(
                f"[UDP ERROR] "
                f"{type(error).__name__}: "
                f"{error}",
                flush=True
            )


# ============================================================
# MAIN
# ============================================================

def main():

    initialize_kubernetes()

    monitor_thread = (
        threading.Thread(
            target=monitor_workers,
            daemon=True
        )
    )

    monitor_thread.start()

    start_udp_server()


if __name__ == "__main__":
    main()
