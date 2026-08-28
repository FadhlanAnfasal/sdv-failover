import csv
import json
import os
import queue
import signal
import subprocess
import threading
import time
from datetime import datetime


# ============================================================
# CONFIGURATION
# ============================================================

CLUSTER_NAME = "sdv-cluster"
NAMESPACE = "sdv-stf"

MASTER = "k3d-sdv-cluster-server-0"

WORKER_1 = "k3d-sdv-cluster-agent-0"
WORKER_2 = "k3d-sdv-cluster-agent-1"
WORKER_3 = "k3d-sdv-cluster-agent-2"

FAILED_CONTAINER = WORKER_1

WORKLOAD_LABEL = "app=sdv-workload"
HEARTBEAT_LABEL = "app=heartbeat"

MANIFEST_DIR = "kubernetes/stf"

RESULT_FILE = "results/raw/stf_results.csv"

LOCAL_PORT = 8000

POLL_INTERVAL = 0.25

NODE_READY_TIMEOUT = 120
WORKLOAD_READY_TIMEOUT = 120
HEARTBEAT_READY_TIMEOUT = 120

WATCHDOG_ALIVE_TIMEOUT = 60
FAILOVER_TIMEOUT = 120


# ============================================================
# GLOBAL PROCESS STATE
# ============================================================

port_forward_process = None
traci_process = None
watchdog_log_process = None

watchdog_queue = queue.Queue()


# ============================================================
# COMMAND HELPERS
# ============================================================

def run(command, check=True, capture=True):

    print(
        "$ " + " ".join(command)
    )

    return subprocess.run(
        command,
        check=check,
        text=True,
        capture_output=capture
    )


def kubectl_json(args):

    result = run(
        ["kubectl"] + args,
        capture=True
    )

    return json.loads(
        result.stdout
    )


# ============================================================
# KUBERNETES API
# ============================================================

def wait_for_api():

    print(
        "\n[WAIT] Kubernetes API..."
    )

    deadline = (
        time.monotonic()
        + 60
    )

    while time.monotonic() < deadline:

        result = subprocess.run(
            [
                "kubectl",
                "get",
                "nodes"
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )

        if result.returncode == 0:

            print(
                "[OK] Kubernetes API ready"
            )

            return

        time.sleep(2)

    raise RuntimeError(
        "Kubernetes API did not become ready."
    )


# ============================================================
# NODE HELPERS
# ============================================================

def node_ready(node_name):

    try:

        node = kubectl_json([
            "get",
            "node",
            node_name,
            "-o",
            "json"
        ])

    except subprocess.CalledProcessError:

        return False

    conditions = (
        node
        .get("status", {})
        .get("conditions", [])
    )

    for condition in conditions:

        if (
            condition.get("type")
            == "Ready"
        ):

            return (
                condition.get("status")
                == "True"
            )

    return False


def wait_node_ready(
    node_name,
    timeout=NODE_READY_TIMEOUT
):

    print(
        f"[WAIT] {node_name} -> Ready"
    )

    deadline = (
        time.monotonic()
        + timeout
    )

    while time.monotonic() < deadline:

        if node_ready(node_name):

            print(
                f"[OK] {node_name} Ready"
            )

            return

        time.sleep(1)

    raise TimeoutError(
        f"{node_name} did not become Ready "
        f"within {timeout} seconds."
    )


def wait_all_nodes_ready():

    for node in [
        MASTER,
        WORKER_1,
        WORKER_2,
        WORKER_3
    ]:

        wait_node_ready(node)


def label_nodes():

    labels = {
        MASTER:
            "master",

        WORKER_1:
            "worker-1",

        WORKER_2:
            "worker-2",

        WORKER_3:
            "worker-3"
    }

    for node, role in labels.items():

        run([
            "kubectl",
            "label",
            "node",
            node,
            f"sdv-role={role}",
            "--overwrite"
        ])


def uncordon_all():

    for node in [
        WORKER_1,
        WORKER_2,
        WORKER_3
    ]:

        subprocess.run(
            [
                "kubectl",
                "uncordon",
                node
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )


# ============================================================
# POD HELPERS
# ============================================================

def pod_ready(pod):

    conditions = (
        pod
        .get("status", {})
        .get("conditions", [])
    )

    for condition in conditions:

        if (
            condition.get("type") == "Ready"
            and
            condition.get("status") == "True"
        ):

            return True

    return False


def get_pods(label):

    try:

        data = kubectl_json([
            "get",
            "pods",
            "-n",
            NAMESPACE,
            "-l",
            label,
            "-o",
            "json"
        ])

        return data.get(
            "items",
            []
        )

    except subprocess.CalledProcessError:

        return []


def wait_pod_on_node(
    label,
    node_name,
    timeout
):

    print(
        f"[WAIT] {label} "
        f"on {node_name}"
    )

    deadline = (
        time.monotonic()
        + timeout
    )

    while time.monotonic() < deadline:

        pods = get_pods(
            label
        )

        for pod in pods:

            current_node = (
                pod
                .get("spec", {})
                .get("nodeName")
            )

            if (
                current_node == node_name
                and
                pod_ready(pod)
            ):

                pod_name = (
                    pod["metadata"]["name"]
                )

                print(
                    f"[OK] {pod_name}"
                )

                print(
                    f"     Node: "
                    f"{current_node}"
                )

                return pod_name

        time.sleep(1)

    raise TimeoutError(
        f"No Ready Pod with label {label} "
        f"on {node_name}."
    )


# ============================================================
# CLEAN / PREPARE
# ============================================================

def delete_namespace():

    subprocess.run(
        [
            "kubectl",
            "delete",
            "namespace",
            NAMESPACE,
            "--ignore-not-found=true",
            "--wait=true",
            "--timeout=120s"
        ],
        check=False
    )


def prepare_experiment():

    print()
    print("=" * 65)
    print("SENSOR-TRIGGERED FAILOVER (STF) EXPERIMENT")
    print("=" * 65)

    run(
        [
            "k3d",
            "cluster",
            "start",
            CLUSTER_NAME
        ],
        check=False
    )

    wait_for_api()

    # Pastikan semua worker hidup.
    for worker in [
        WORKER_1,
        WORKER_2,
        WORKER_3
    ]:

        subprocess.run(
            [
                "docker",
                "start",
                worker
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )

    wait_all_nodes_ready()

    label_nodes()

    uncordon_all()

    delete_namespace()

    # Paksa workload dan heartbeat
    # pertama kali berada di Worker 1.
    print()
    print(
        "[SETUP] Cordoning Worker 2 "
        "and Worker 3"
    )

    run([
        "kubectl",
        "cordon",
        WORKER_2
    ])

    run([
        "kubectl",
        "cordon",
        WORKER_3
    ])

    print()
    print(
        "[DEPLOY] Applying STF manifests..."
    )

    run([
        "kubectl",
        "apply",
        "-f",
        MANIFEST_DIR
    ])

    original_workload = (
        wait_pod_on_node(
            WORKLOAD_LABEL,
            WORKER_1,
            WORKLOAD_READY_TIMEOUT
        )
    )

    original_heartbeat = (
        wait_pod_on_node(
            HEARTBEAT_LABEL,
            WORKER_1,
            HEARTBEAT_READY_TIMEOUT
        )
    )

    # Worker 2/3 sekarang dibuka sebagai
    # failover destination.
    print()
    print(
        "[SETUP] Opening Worker 2 "
        "and Worker 3"
    )

    run([
        "kubectl",
        "uncordon",
        WORKER_2
    ])

    run([
        "kubectl",
        "uncordon",
        WORKER_3
    ])

    return (
        original_workload,
        original_heartbeat
    )


# ============================================================
# WATCHDOG LOG STREAM
# ============================================================

def watchdog_log_reader():

    global watchdog_log_process

    watchdog_log_process = (
        subprocess.Popen(
            [
                "kubectl",
                "logs",
                "-n",
                NAMESPACE,
                "deployment/watchdog",
                "-f"
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1
        )
    )

    for line in (
        watchdog_log_process.stdout
    ):

        line = (
            line.strip()
        )

        if not line:
            continue

        print(
            f"[WATCHDOG] {line}"
        )

        watchdog_queue.put(
            (
                time.monotonic_ns(),
                line
            )
        )


def start_watchdog_log():

    thread = threading.Thread(
        target=watchdog_log_reader,
        daemon=True
    )

    thread.start()

    time.sleep(2)


# ============================================================
# PORT FORWARD
# ============================================================

def start_port_forward():

    global port_forward_process

    print()
    print(
        "[PORT-FORWARD] "
        "localhost:8000 -> sdv-workload:8000"
    )

    port_forward_process = (
        subprocess.Popen(
            [
                "kubectl",
                "port-forward",
                "-n",
                NAMESPACE,
                "service/sdv-workload",
                f"{LOCAL_PORT}:8000"
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True
        )
    )

    deadline = (
        time.monotonic()
        + 15
    )

    while time.monotonic() < deadline:

        if (
            port_forward_process.poll()
            is not None
        ):

            output = (
                port_forward_process
                .stdout
                .read()
            )

            raise RuntimeError(
                "Port-forward failed:\n"
                + output
            )

        try:

            result = (
                subprocess.run(
                    [
                        "curl",
                        "-s",
                        "-o",
                        "/dev/null",
                        "-w",
                        "%{http_code}",
                        f"http://localhost:"
                        f"{LOCAL_PORT}/health"
                    ],
                    capture_output=True,
                    text=True,
                    timeout=2
                )
            )

            if (
                result.stdout.strip()
                == "200"
            ):

                print(
                    "[OK] Port-forward ready"
                )

                return

        except Exception:
            pass

        time.sleep(0.5)

    raise TimeoutError(
        "Port-forward did not become ready."
    )


# ============================================================
# SUMO / TRACI
# ============================================================

def start_traci():

    global traci_process

    print()
    print(
        "[SUMO] Starting TraCI reader..."
    )

    traci_process = (
        subprocess.Popen(
            [
                "python",
                "-m",
                "src.vehicle_service."
                "traci_reader"
            ]
        )
    )

    print(
        f"[SUMO] PID={traci_process.pid}"
    )


# ============================================================
# WAIT FOR HEARTBEAT
# ============================================================

def wait_for_alive():

    print()
    print(
        "[WAIT] Waiting for Watchdog "
        "to receive Worker 1 heartbeat..."
    )

    deadline = (
        time.monotonic()
        + WATCHDOG_ALIVE_TIMEOUT
    )

    while time.monotonic() < deadline:

        try:

            _, line = (
                watchdog_queue.get(
                    timeout=1
                )
            )

        except queue.Empty:

            if (
                traci_process is not None
                and
                traci_process.poll()
                is not None
            ):

                raise RuntimeError(
                    "TraCI/SUMO stopped before "
                    "heartbeat became active."
                )

            continue

        if (
            "[ALIVE]"
            in line
            and
            "worker-1"
            in line
        ):

            print()
            print(
                "[OK] STF armed."
            )

            print(
                "     Worker 1 heartbeat "
                "is being monitored."
            )

            return

    raise TimeoutError(
        "Watchdog did not receive "
        "Worker 1 heartbeat."
    )


# ============================================================
# FAILURE
# ============================================================

def inject_failure():

    print()
    print("=" * 65)
    print("FAILURE INJECTION")
    print("=" * 65)

    failure_timestamp = (
        datetime
        .now()
        .astimezone()
        .isoformat(
            timespec="milliseconds"
        )
    )

    # Catat waktu tepat sebelum
    # perintah stop dieksekusi.
    t_failure = (
        time.monotonic_ns()
    )

    print(
        f"[FAILURE] Stopping "
        f"{WORKER_1}"
    )

    run([
        "docker",
        "stop",
        "-t",
        "0",
        FAILED_CONTAINER
    ])

    print(
        f"[TIME] "
        f"{failure_timestamp}"
    )

    return (
        t_failure,
        failure_timestamp
    )


# ============================================================
# WATCHDOG DETECTION
# ============================================================

def wait_watchdog_failure(
    t_failure
):

    print()
    print(
        "[WAIT] Waiting for Watchdog "
        "failure detection..."
    )

    deadline = (
        time.monotonic()
        + 30
    )

    t_detect = None
    t_delete = None

    while time.monotonic() < deadline:

        try:

            event_ns, line = (
                watchdog_queue.get(
                    timeout=1
                )
            )

        except queue.Empty:
            continue

        if (
            t_detect is None
            and
            "[FAILURE]"
            in line
            and
            "worker-1 FAILED"
            in line
        ):

            t_detect = event_ns

            delay = (
                (
                    t_detect
                    - t_failure
                )
                / 1_000_000_000
            )

            print()
            print(
                "[DETECTED] Watchdog "
                "detected Worker 1 failure"
            )

            print(
                f"           Delay: "
                f"{delay:.3f} s"
            )

        if (
            "[RECOVERY]"
            in line
            and
            "Delete request sent"
            in line
        ):

            t_delete = event_ns

            delete_delay = (
                (
                    t_delete
                    - t_failure
                )
                / 1_000_000_000
            )

            print(
                "[DELETE] Pod deletion "
                "requested"
            )

            print(
                f"         Delay: "
                f"{delete_delay:.3f} s"
            )

            break

    if t_detect is None:

        raise TimeoutError(
            "Watchdog did not detect "
            "Worker 1 failure."
        )

    if t_delete is None:

        raise TimeoutError(
            "Watchdog detected failure but "
            "did not issue Pod deletion."
        )

    return (
        t_detect,
        t_delete
    )


# ============================================================
# WAIT FOR REPLACEMENT
# ============================================================

def wait_for_replacement(
    original_pod,
    t_failure
):

    print()
    print(
        "[WAIT] Waiting for replacement "
        "sdv-workload..."
    )

    deadline = (
        time.monotonic()
        + FAILOVER_TIMEOUT
    )

    replacement_seen_ns = None

    replacement_pod = None
    replacement_node = None

    while time.monotonic() < deadline:

        pods = get_pods(
            WORKLOAD_LABEL
        )

        for pod in pods:

            pod_name = (
                pod
                .get("metadata", {})
                .get("name")
            )

            node = (
                pod
                .get("spec", {})
                .get("nodeName")
            )

            deleting = (
                pod
                .get("metadata", {})
                .get("deletionTimestamp")
                is not None
            )

            if (
                pod_name != original_pod
                and
                node in [
                    WORKER_2,
                    WORKER_3
                ]
                and
                not deleting
            ):

                if (
                    replacement_seen_ns
                    is None
                ):

                    replacement_seen_ns = (
                        time.monotonic_ns()
                    )

                    replacement_pod = (
                        pod_name
                    )

                    replacement_node = (
                        node
                    )

                    delay = (
                        (
                            replacement_seen_ns
                            - t_failure
                        )
                        / 1_000_000_000
                    )

                    print()
                    print(
                        "[REPLACEMENT] "
                        "New workload scheduled"
                    )

                    print(
                        f"              Pod  : "
                        f"{replacement_pod}"
                    )

                    print(
                        f"              Node : "
                        f"{replacement_node}"
                    )

                    print(
                        f"              Delay: "
                        f"{delay:.3f} s"
                    )

                if pod_ready(pod):

                    t_recovery = (
                        time.monotonic_ns()
                    )

                    failover_delay = (
                        (
                            t_recovery
                            - t_failure
                        )
                        / 1_000_000_000
                    )

                    print()
                    print(
                        "[RECOVERED] Replacement "
                        "workload is Ready"
                    )

                    print(
                        f"            Delay: "
                        f"{failover_delay:.3f} s"
                    )

                    return {
                        "replacement_pod":
                            replacement_pod,

                        "replacement_node":
                            replacement_node,

                        "replacement_seen_ns":
                            replacement_seen_ns,

                        "recovery_ns":
                            t_recovery
                    }

        time.sleep(
            POLL_INTERVAL
        )

    raise TimeoutError(
        "Replacement workload did not "
        f"become Ready within "
        f"{FAILOVER_TIMEOUT} seconds."
    )


# ============================================================
# CSV
# ============================================================

def save_result(
    original_pod,
    failure_timestamp,
    t_failure,
    t_detect,
    t_delete,
    replacement
):

    os.makedirs(
        "results/raw",
        exist_ok=True
    )

    detection_delay = (
        (
            t_detect
            - t_failure
        )
        / 1_000_000_000
    )

    delete_delay = (
        (
            t_delete
            - t_failure
        )
        / 1_000_000_000
    )

    replacement_delay = (
        (
            replacement[
                "replacement_seen_ns"
            ]
            - t_failure
        )
        / 1_000_000_000
    )

    failover_delay = (
        (
            replacement[
                "recovery_ns"
            ]
            - t_failure
        )
        / 1_000_000_000
    )

    row = {
        "experiment":
            "stf",

        "failure_timestamp":
            failure_timestamp,

        "original_pod":
            original_pod,

        "original_node":
            WORKER_1,

        "replacement_pod":
            replacement[
                "replacement_pod"
            ],

        "replacement_node":
            replacement[
                "replacement_node"
            ],

        "watchdog_detection_delay_s":
            round(
                detection_delay,
                3
            ),

        "pod_delete_request_delay_s":
            round(
                delete_delay,
                3
            ),

        "replacement_schedule_delay_s":
            round(
                replacement_delay,
                3
            ),

        "failover_delay_s":
            round(
                failover_delay,
                3
            )
    }

    fieldnames = list(
        row.keys()
    )

    with open(
        RESULT_FILE,
        "w",
        newline=""
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=fieldnames
        )

        writer.writeheader()

        writer.writerow(
            row
        )

    print()
    print("=" * 65)
    print("STF RESULT")
    print("=" * 65)

    print(
        f"Watchdog detection : "
        f"{row['watchdog_detection_delay_s']} s"
    )

    print(
        f"Pod delete request : "
        f"{row['pod_delete_request_delay_s']} s"
    )

    print(
        f"Pod scheduled      : "
        f"{row['replacement_schedule_delay_s']} s"
    )

    print(
        f"Total failover     : "
        f"{row['failover_delay_s']} s"
    )

    print(
        f"Replacement node   : "
        f"{row['replacement_node']}"
    )

    print("=" * 65)

    print()
    print(
        f"[CSV] Saved to "
        f"{RESULT_FILE}"
    )


# ============================================================
# CLEANUP
# ============================================================

def stop_process(
    process,
    name
):

    if process is None:
        return

    if (
        process.poll()
        is not None
    ):
        return

    print(
        f"[CLEANUP] Stopping {name}..."
    )

    try:

        process.terminate()

        process.wait(
            timeout=5
        )

    except subprocess.TimeoutExpired:

        process.kill()


def cleanup():

    global traci_process
    global port_forward_process
    global watchdog_log_process

    stop_process(
        traci_process,
        "TraCI/SUMO"
    )

    stop_process(
        port_forward_process,
        "port-forward"
    )

    stop_process(
        watchdog_log_process,
        "Watchdog log stream"
    )

    print()
    print(
        "[RESTORE] Starting Worker 1..."
    )

    subprocess.run(
        [
            "docker",
            "start",
            WORKER_1
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL
    )

    uncordon_all()

    try:

        wait_node_ready(
            WORKER_1
        )

    except Exception as error:

        print(
            f"[WARNING] Worker 1 restore: "
            f"{error}"
        )


# ============================================================
# MAIN
# ============================================================

def main():

    try:

        # ----------------------------------------------------
        # PREPARE STF
        # ----------------------------------------------------

        (
            original_workload,
            original_heartbeat
        ) = prepare_experiment()

        print()
        print(
            f"[INITIAL] Workload : "
            f"{original_workload}"
        )

        print(
            f"[INITIAL] Heartbeat: "
            f"{original_heartbeat}"
        )

        # ----------------------------------------------------
        # WATCHDOG LOG
        # ----------------------------------------------------

        start_watchdog_log()

        # ----------------------------------------------------
        # SUMO -> WORKLOAD
        # ----------------------------------------------------

        start_port_forward()

        start_traci()

        # ----------------------------------------------------
        # WAIT HEARTBEAT
        # ----------------------------------------------------

        wait_for_alive()

        print()
        print(
            "[STABLE] Waiting 2 seconds "
            "before failure..."
        )

        time.sleep(2)

        # ----------------------------------------------------
        # INJECT FAILURE
        # ----------------------------------------------------

        (
            t_failure,
            failure_timestamp
        ) = inject_failure()

        # ----------------------------------------------------
        # WATCHDOG DETECTION
        # ----------------------------------------------------

        (
            t_detect,
            t_delete
        ) = wait_watchdog_failure(
            t_failure
        )

        # ----------------------------------------------------
        # WORKLOAD RECOVERY
        # ----------------------------------------------------

        replacement = (
            wait_for_replacement(
                original_workload,
                t_failure
            )
        )

        # ----------------------------------------------------
        # SAVE CSV
        # ----------------------------------------------------

        save_result(
            original_workload,
            failure_timestamp,
            t_failure,
            t_detect,
            t_delete,
            replacement
        )

        print()
        print(
            "✅ STF EXPERIMENT SUCCESS"
        )

    except KeyboardInterrupt:

        print()
        print(
            "[STOP] Experiment interrupted."
        )

    except Exception as error:

        print()
        print(
            f"[ERROR] "
            f"{type(error).__name__}: "
            f"{error}"
        )

        raise

    finally:

        cleanup()


if __name__ == "__main__":
    main()
