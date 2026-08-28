import csv
import json
import os
import queue
import subprocess
import sys
import threading
import time
from datetime import datetime


# ============================================================
# CONFIGURATION
# ============================================================

CLUSTER_NAME = "sdv-cluster"
NAMESPACE = "sdv-warm"

MASTER = "k3d-sdv-cluster-server-0"

WORKER_1 = "k3d-sdv-cluster-agent-0"
WORKER_2 = "k3d-sdv-cluster-agent-1"
WORKER_3 = "k3d-sdv-cluster-agent-2"

FAILED_CONTAINER = WORKER_1

ACTIVE_LABEL = (
    "app=sdv-workload,"
    "failover-state=active"
)

STANDBY_LABEL = (
    "app=sdv-workload,"
    "failover-state=standby"
)

HEARTBEAT_LABEL = "app=heartbeat"
WATCHDOG_LABEL = "app=watchdog"

SERVICE_NAME = "sdv-workload"

RESULT_FILE = (
    "results/raw/"
    "warm_standby_results.csv"
)

LOCAL_PORT = 8000

NODE_READY_TIMEOUT = 120
POD_READY_TIMEOUT = 120

WATCHDOG_ALIVE_TIMEOUT = 60
WATCHDOG_FAILURE_TIMEOUT = 30
TAKEOVER_TIMEOUT = 30

POLL_INTERVAL = 0.10


# ============================================================
# PROCESS STATE
# ============================================================

port_forward_process = None
traci_process = None
watchdog_log_process = None

watchdog_queue = queue.Queue()


# ============================================================
# COMMAND HELPERS
# ============================================================

def run(
    command,
    check=True,
    capture=True
):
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
        f"{node_name} did not become "
        f"Ready within {timeout} seconds."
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
        MASTER: "master",
        WORKER_1: "worker-1",
        WORKER_2: "worker-2",
        WORKER_3: "worker-3"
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
            condition.get("type")
            == "Ready"
            and
            condition.get("status")
            == "True"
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


def wait_ready_pod(
    label,
    expected_node=None,
    timeout=POD_READY_TIMEOUT
):

    print()
    print(
        f"[WAIT] Ready Pod: {label}"
    )

    deadline = (
        time.monotonic()
        + timeout
    )

    while time.monotonic() < deadline:

        pods = get_pods(label)

        for pod in pods:

            node = (
                pod
                .get("spec", {})
                .get("nodeName")
            )

            if (
                expected_node is not None
                and
                node != expected_node
            ):
                continue

            if pod_ready(pod):

                name = (
                    pod["metadata"]["name"]
                )

                uid = (
                    pod["metadata"]["uid"]
                )

                ip = (
                    pod
                    .get("status", {})
                    .get("podIP")
                )

                print(
                    f"[OK] Pod : {name}"
                )

                print(
                    f"     Node: {node}"
                )

                print(
                    f"     UID : {uid}"
                )

                print(
                    f"     IP  : {ip}"
                )

                return {
                    "name": name,
                    "uid": uid,
                    "node": node,
                    "ip": ip
                }

        time.sleep(1)

    raise TimeoutError(
        f"No Ready Pod found for "
        f"{label}"
    )


def get_pod_by_name(pod_name):

    try:

        return kubectl_json([
            "get",
            "pod",
            pod_name,
            "-n",
            NAMESPACE,
            "-o",
            "json"
        ])

    except subprocess.CalledProcessError:

        return None


# ============================================================
# SERVICE HELPERS
# ============================================================

def get_service_selector():

    service = kubectl_json([
        "get",
        "service",
        SERVICE_NAME,
        "-n",
        NAMESPACE,
        "-o",
        "json"
    ])

    return (
        service
        .get("spec", {})
        .get("selector", {})
    )


def verify_initial_service():

    selector = (
        get_service_selector()
    )

    print()
    print(
        f"[SERVICE] Initial selector: "
        f"{selector}"
    )

    if (
        selector.get(
            "failover-state"
        )
        != "active"
    ):

        raise RuntimeError(
            "Initial Service is not "
            "pointing to ACTIVE workload."
        )

    print(
        "[OK] Service -> ACTIVE"
    )


def service_points_to_standby():

    try:

        selector = (
            get_service_selector()
        )

    except Exception:

        return False

    return (
        selector.get(
            "failover-state"
        )
        == "standby"
    )


def endpoints_point_to_standby(
    standby_pod_name
):

    try:

        endpoints = kubectl_json([
            "get",
            "endpoints",
            SERVICE_NAME,
            "-n",
            NAMESPACE,
            "-o",
            "json"
        ])

    except Exception:

        return False

    subsets = (
        endpoints.get(
            "subsets",
            []
        )
    )

    for subset in subsets:

        addresses = (
            subset.get(
                "addresses",
                []
            )
        )

        for address in addresses:

            target_ref = (
                address.get(
                    "targetRef",
                    {}
                )
            )

            if (
                target_ref.get("name")
                == standby_pod_name
            ):

                return True

    return False


# ============================================================
# SERVICE HEALTH FROM WATCHDOG POD
# ============================================================

def get_watchdog_pod():

    pods = get_pods(
        WATCHDOG_LABEL
    )

    for pod in pods:

        if pod_ready(pod):

            return (
                pod["metadata"]["name"]
            )

    return None


def service_health_from_cluster():

    watchdog_pod = (
        get_watchdog_pod()
    )

    if watchdog_pod is None:

        return False

    python_code = (
        "import urllib.request;"
        "r=urllib.request.urlopen("
        "'http://sdv-workload:8000/health',"
        "timeout=2);"
        "print(r.status)"
    )

    result = subprocess.run(
        [
            "kubectl",
            "exec",
            "-n",
            NAMESPACE,
            watchdog_pod,
            "--",
            "python",
            "-c",
            python_code
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True
    )

    if result.returncode != 0:

        return False

    return (
        "200"
        in result.stdout
    )


# ============================================================
# MANIFEST DEPLOYMENT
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


def deploy_manifests():

    files = [
        "kubernetes/warm-standby/"
        "00-namespace.yaml",

        "kubernetes/warm-standby/"
        "05-watchdog-rbac.yaml",

        "kubernetes/warm-standby/"
        "10-watchdog.yaml",

        "kubernetes/warm-standby/"
        "20-active-workload.yaml",

        "kubernetes/warm-standby/"
        "21-standby-workload.yaml",

        "kubernetes/warm-standby/"
        "30-heartbeat.yaml"
    ]

    for manifest in files:

        run([
            "kubectl",
            "apply",
            "-f",
            manifest
        ])


# ============================================================
# PREPARE EXPERIMENT
# ============================================================

def prepare_experiment():

    print()
    print("=" * 70)
    print("STF + WARM STANDBY EXPERIMENT")
    print("=" * 70)

    # Start entire k3d cluster.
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

    # Pastikan seluruh worker hidup.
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

    print()
    print(
        "[DEPLOY] Warm Standby manifests"
    )

    deploy_manifests()

    # --------------------------------------------------------
    # ACTIVE MUST BE WORKER 1
    # --------------------------------------------------------

    active = wait_ready_pod(
        ACTIVE_LABEL,
        expected_node=WORKER_1
    )

    # --------------------------------------------------------
    # STANDBY MUST ALREADY BE WORKER 3
    # --------------------------------------------------------

    standby = wait_ready_pod(
        STANDBY_LABEL,
        expected_node=WORKER_3
    )

    # --------------------------------------------------------
    # HEARTBEAT MUST BE WORKER 1
    # --------------------------------------------------------

    heartbeat = wait_ready_pod(
        HEARTBEAT_LABEL,
        expected_node=WORKER_1
    )

    # --------------------------------------------------------
    # WATCHDOG MUST BE MASTER
    # --------------------------------------------------------

    watchdog = wait_ready_pod(
        WATCHDOG_LABEL,
        expected_node=MASTER
    )

    verify_initial_service()

    print()
    print("=" * 70)
    print("INITIAL WARM-STANDBY STATE")
    print("=" * 70)

    print(
        f"ACTIVE  : "
        f"{active['name']} "
        f"@ {active['node']}"
    )

    print(
        f"STANDBY : "
        f"{standby['name']} "
        f"@ {standby['node']}"
    )

    print(
        f"HEARTBEAT: "
        f"{heartbeat['name']} "
        f"@ {heartbeat['node']}"
    )

    print(
        f"WATCHDOG : "
        f"{watchdog['name']} "
        f"@ {watchdog['node']}"
    )

    print(
        "Service -> ACTIVE"
    )

    print("=" * 70)

    return {
        "active": active,
        "standby": standby,
        "heartbeat": heartbeat,
        "watchdog": watchdog
    }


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

        line = line.strip()

        if not line:
            continue

        event_ns = (
            time.monotonic_ns()
        )

        print(
            f"[WATCHDOG] {line}"
        )

        watchdog_queue.put(
            (
                event_ns,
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
        "Service ACTIVE -> localhost:8000"
    )

    port_forward_process = (
        subprocess.Popen(
            [
                "kubectl",
                "port-forward",
                "-n",
                NAMESPACE,
                "service/"
                + SERVICE_NAME,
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

            result = subprocess.run(
                [
                    "curl",
                    "-s",
                    "-o",
                    "/dev/null",
                    "-w",
                    "%{http_code}",
                    "http://localhost:"
                    f"{LOCAL_PORT}/health"
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=2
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
                sys.executable,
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
        "[WAIT] Waiting for "
        "Worker 1 heartbeat..."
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
                    "SUMO/TraCI stopped before "
                    "STF became armed."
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
                "[OK] STF armed"
            )

            print(
                "     Worker 1 heartbeat active"
            )

            return

    raise TimeoutError(
        "Watchdog did not receive "
        "Worker 1 heartbeat."
    )


# ============================================================
# FAILURE INJECTION
# ============================================================

def inject_failure():

    print()
    print("=" * 70)
    print("FAILURE INJECTION")
    print("=" * 70)

    failure_timestamp = (
        datetime
        .now()
        .astimezone()
        .isoformat(
            timespec="milliseconds"
        )
    )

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
        f"[TIME] {failure_timestamp}"
    )

    return (
        t_failure,
        failure_timestamp
    )


# ============================================================
# WATCHDOG WARM EVENTS
# ============================================================

def wait_for_warm_events(
    t_failure
):

    print()
    print(
        "[WAIT] Waiting for Watchdog "
        "warm-standby takeover..."
    )

    deadline = (
        time.monotonic()
        + WATCHDOG_FAILURE_TIMEOUT
    )

    t_detect = None
    t_switch = None
    t_activation = None

    while time.monotonic() < deadline:

        try:

            event_ns, line = (
                watchdog_queue.get(
                    timeout=1
                )
            )

        except queue.Empty:
            continue

        # ----------------------------------------------------
        # WATCHDOG DETECTION
        # ----------------------------------------------------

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
                "[DETECTED] "
                "Watchdog detected failure"
            )

            print(
                f"           Delay: "
                f"{delay:.3f} s"
            )

        # ----------------------------------------------------
        # SERVICE SWITCH
        # ----------------------------------------------------

        if (
            t_switch is None
            and
            "[WARM]"
            in line
            and
            "Service switched to standby"
            in line
        ):

            t_switch = event_ns

            delay = (
                (
                    t_switch
                    - t_failure
                )
                / 1_000_000_000
            )

            print()
            print(
                "[SWITCH] Service -> STANDBY"
            )

            print(
                f"         Delay: "
                f"{delay:.3f} s"
            )

        # ----------------------------------------------------
        # WATCHDOG ACTIVATION COMPLETE
        # ----------------------------------------------------

        if (
            "[WARM]"
            in line
            and
            "Warm standby activation complete"
            in line
        ):

            t_activation = event_ns

            delay = (
                (
                    t_activation
                    - t_failure
                )
                / 1_000_000_000
            )

            print()
            print(
                "[ACTIVATION] "
                "Warm standby activation complete"
            )

            print(
                f"             Delay: "
                f"{delay:.3f} s"
            )

            break

    if t_detect is None:

        raise TimeoutError(
            "Watchdog did not detect "
            "Worker 1 failure."
        )

    if t_switch is None:

        raise TimeoutError(
            "Watchdog detected failure but "
            "Service was not switched "
            "to standby."
        )

    if t_activation is None:

        raise TimeoutError(
            "Warm standby activation "
            "did not complete."
        )

    return (
        t_detect,
        t_switch,
        t_activation
    )


# ============================================================
# VERIFY WARM STANDBY
# ============================================================

def verify_standby_same_pod(
    standby_before
):

    pod = get_pod_by_name(
        standby_before["name"]
    )

    if pod is None:

        return False

    current_uid = (
        pod["metadata"]["uid"]
    )

    current_node = (
        pod
        .get("spec", {})
        .get("nodeName")
    )

    if (
        current_uid
        != standby_before["uid"]
    ):

        return False

    if (
        current_node
        != WORKER_3
    ):

        return False

    if not pod_ready(pod):

        return False

    return True


def wait_for_takeover(
    standby_before,
    t_failure
):

    print()
    print(
        "[VERIFY] Waiting for "
        "Service endpoint takeover..."
    )

    deadline = (
        time.monotonic()
        + TAKEOVER_TIMEOUT
    )

    while time.monotonic() < deadline:

        # Service selector changed?
        selector_ok = (
            service_points_to_standby()
        )

        # Same standby Pod still alive?
        same_pod = (
            verify_standby_same_pod(
                standby_before
            )
        )

        # Endpoint now references standby?
        endpoint_ok = (
            endpoints_point_to_standby(
                standby_before[
                    "name"
                ]
            )
        )

        if (
            selector_ok
            and
            same_pod
            and
            endpoint_ok
        ):

            # Test actual Service from another
            # Pod inside the cluster.
            if service_health_from_cluster():

                t_recovery = (
                    time.monotonic_ns()
                )

                delay = (
                    (
                        t_recovery
                        - t_failure
                    )
                    / 1_000_000_000
                )

                print()
                print(
                    "[RECOVERED] "
                    "Standby is serving traffic"
                )

                print(
                    f"            Pod : "
                    f"{standby_before['name']}"
                )

                print(
                    f"            Node: "
                    f"{standby_before['node']}"
                )

                print(
                    f"            Delay: "
                    f"{delay:.3f} s"
                )

                return t_recovery

        time.sleep(
            POLL_INTERVAL
        )

    raise TimeoutError(
        "Warm standby takeover was not "
        f"verified within "
        f"{TAKEOVER_TIMEOUT} seconds."
    )


# ============================================================
# SAVE CSV
# ============================================================

def save_result(
    state,
    failure_timestamp,
    t_failure,
    t_detect,
    t_switch,
    t_activation,
    t_recovery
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

    switch_delay = (
        (
            t_switch
            - t_failure
        )
        / 1_000_000_000
    )

    activation_delay = (
        (
            t_activation
            - t_failure
        )
        / 1_000_000_000
    )

    failover_delay = (
        (
            t_recovery
            - t_failure
        )
        / 1_000_000_000
    )

    standby = (
        state["standby"]
    )

    row = {
        "experiment":
            "stf_warm_standby",

        "failure_timestamp":
            failure_timestamp,

        "active_pod":
            state[
                "active"
            ][
                "name"
            ],

        "active_node":
            state[
                "active"
            ][
                "node"
            ],

        "standby_pod":
            standby[
                "name"
            ],

        "standby_uid":
            standby[
                "uid"
            ],

        "standby_node":
            standby[
                "node"
            ],

        "watchdog_detection_delay_s":
            round(
                detection_delay,
                3
            ),

        "service_switch_delay_s":
            round(
                switch_delay,
                3
            ),

        "warm_activation_delay_s":
            round(
                activation_delay,
                3
            ),

        "failover_delay_s":
            round(
                failover_delay,
                3
            ),

        "standby_recreated":
            "no",

        "service_target_after_failover":
            "standby",

        "service_health":
            "healthy"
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

        writer.writerow(row)

    print()
    print("=" * 70)
    print("WARM STANDBY RESULT")
    print("=" * 70)

    print(
        f"Watchdog detection : "
        f"{row['watchdog_detection_delay_s']} s"
    )

    print(
        f"Service switch     : "
        f"{row['service_switch_delay_s']} s"
    )

    print(
        f"Warm activation    : "
        f"{row['warm_activation_delay_s']} s"
    )

    print(
        f"Total failover     : "
        f"{row['failover_delay_s']} s"
    )

    print(
        f"Standby Pod        : "
        f"{row['standby_pod']}"
    )

    print(
        f"Standby Node       : "
        f"{row['standby_node']}"
    )

    print(
        "Standby recreated  : NO"
    )

    print(
        "Service            : HEALTHY"
    )

    print("=" * 70)

    print()
    print(
        f"[CSV] Saved to:"
    )

    print(
        f"      {RESULT_FILE}"
    )


# ============================================================
# PROCESS CLEANUP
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

    # Jangan tinggalkan Worker 1 mati.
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

        print(
            "[OK] Worker 1 restored"
        )

    except Exception as error:

        print(
            f"[WARNING] "
            f"Worker 1 restore: {error}"
        )


# ============================================================
# MAIN
# ============================================================

def main():

    try:

        # ----------------------------------------------------
        # 1. PREPARE ACTIVE + PREINITIALIZED STANDBY
        # ----------------------------------------------------

        state = (
            prepare_experiment()
        )

        # ----------------------------------------------------
        # 2. WATCHDOG LOG STREAM
        # ----------------------------------------------------

        start_watchdog_log()

        # ----------------------------------------------------
        # 3. SUMO -> ACTIVE
        # ----------------------------------------------------

        start_port_forward()

        start_traci()

        # ----------------------------------------------------
        # 4. WAIT UNTIL STF ARMED
        # ----------------------------------------------------

        wait_for_alive()

        print()
        print(
            "[STABLE] Waiting 2 seconds "
            "before failure..."
        )

        time.sleep(2)

        # Double-check standby has not changed
        # before failure.
        if not verify_standby_same_pod(
            state["standby"]
        ):

            raise RuntimeError(
                "Standby Pod changed before "
                "failure injection."
            )

        # ----------------------------------------------------
        # 5. INJECT WORKER 1 FAILURE
        # ----------------------------------------------------

        (
            t_failure,
            failure_timestamp
        ) = inject_failure()

        # ----------------------------------------------------
        # 6. WATCHDOG -> SERVICE SWITCH
        # ----------------------------------------------------

        (
            t_detect,
            t_switch,
            t_activation
        ) = wait_for_warm_events(
            t_failure
        )

        # ----------------------------------------------------
        # 7. VERIFY SAME STANDBY POD TOOK OVER
        # ----------------------------------------------------

        t_recovery = (
            wait_for_takeover(
                state[
                    "standby"
                ],
                t_failure
            )
        )

        # ----------------------------------------------------
        # 8. SAVE CSV
        # ----------------------------------------------------

        save_result(
            state,
            failure_timestamp,
            t_failure,
            t_detect,
            t_switch,
            t_activation,
            t_recovery
        )

        print()
        print(
            "✅ STF + WARM STANDBY "
            "EXPERIMENT SUCCESS"
        )

    except KeyboardInterrupt:

        print()
        print(
            "[STOP] Experiment interrupted"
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
