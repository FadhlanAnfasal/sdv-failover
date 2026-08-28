import csv
import json
import os
import subprocess
import time
from datetime import datetime


# ============================================================
# CONFIGURATION
# ============================================================

CLUSTER_NAME = "sdv-cluster"
NAMESPACE = "sdv-tuned"

MASTER = "k3d-sdv-cluster-server-0"

WORKER_1 = "k3d-sdv-cluster-agent-0"
WORKER_2 = "k3d-sdv-cluster-agent-1"
WORKER_3 = "k3d-sdv-cluster-agent-2"

# Nama Docker container k3d sama dengan nama node agent.
FAILED_CONTAINER = WORKER_1

WORKLOAD_LABEL = "app=sdv-workload"

MANIFEST_DIR = "kubernetes/tuned"

RESULT_FILE = "results/raw/tuned_results.csv"

POLL_INTERVAL = 0.5

# Beri ruang cukup jika recovery ternyata lebih lama.
FAILOVER_TIMEOUT = 180

NODE_READY_TIMEOUT = 120
WORKLOAD_READY_TIMEOUT = 120


# ============================================================
# HELPER
# ============================================================

def run(command, check=True, capture=True):
    print(f"$ {' '.join(command)}")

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

    return json.loads(result.stdout)


# ============================================================
# KUBERNETES API
# ============================================================

def wait_for_api():
    print("\n[WAIT] Waiting for Kubernetes API...")

    deadline = time.monotonic() + 60

    while time.monotonic() < deadline:

        result = subprocess.run(
            ["kubectl", "get", "nodes"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )

        if result.returncode == 0:
            print("[OK] Kubernetes API ready.")
            return

        time.sleep(2)

    raise RuntimeError(
        "Kubernetes API did not become ready."
    )


# ============================================================
# NODE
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

        if condition.get("type") == "Ready":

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

    nodes = [
        MASTER,
        WORKER_1,
        WORKER_2,
        WORKER_3
    ]

    for node in nodes:
        wait_node_ready(node)


def label_nodes():

    labels = {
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
# POD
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


def get_workload_pods():

    try:
        data = kubectl_json([
            "get",
            "pods",
            "-n",
            NAMESPACE,
            "-l",
            WORKLOAD_LABEL,
            "-o",
            "json"
        ])

        return data.get(
            "items",
            []
        )

    except subprocess.CalledProcessError:
        return []


def wait_initial_workload():

    print(
        "\n[WAIT] Initial workload "
        "on Worker 1..."
    )

    deadline = (
        time.monotonic()
        + WORKLOAD_READY_TIMEOUT
    )

    while time.monotonic() < deadline:

        pods = get_workload_pods()

        for pod in pods:

            node = (
                pod
                .get("spec", {})
                .get("nodeName")
            )

            if (
                node == WORKER_1
                and
                pod_ready(pod)
            ):

                name = (
                    pod["metadata"]["name"]
                )

                print(
                    "\n[OK] Initial workload ready"
                )

                print(
                    f"     Pod  : {name}"
                )

                print(
                    f"     Node : {node}"
                )

                return name

        time.sleep(1)

    raise RuntimeError(
        "No READY sdv-workload Pod "
        "found on Worker 1."
    )


# ============================================================
# PREPARE EXPERIMENT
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
    print("=" * 60)
    print("K3s TUNED FAILOVER EXPERIMENT")
    print("=" * 60)

    # Pastikan cluster hidup.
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

    # Pastikan semua worker container hidup.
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

    # Bersihkan experiment sebelumnya.
    delete_namespace()

    # Paksa initial workload masuk Worker 1.
    print(
        "\n[SETUP] Temporarily cordoning Worker 2 and 3"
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

    # Deploy manifest Tuned.
    print(
        "\n[DEPLOY] Applying Tuned manifests..."
    )

    run([
        "kubectl",
        "apply",
        "-f",
        MANIFEST_DIR
    ])

    original_pod = (
        wait_initial_workload()
    )

    # Worker 2 dan Worker 3 sekarang
    # dibuka sebagai failover target.
    print(
        "\n[SETUP] Opening Worker 2 and 3 "
        "for failover"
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

    return original_pod


# ============================================================
# FAILURE INJECTION
# ============================================================

def inject_failure():

    print()
    print("=" * 60)
    print("FAILURE INJECTION")
    print("=" * 60)

    # Monotonic clock dipakai untuk pengukuran
    # agar tidak terpengaruh perubahan wall clock.
    t_failure = (
        time.monotonic_ns()
    )

    failure_timestamp = (
        datetime
        .now()
        .astimezone()
        .isoformat(
            timespec="milliseconds"
        )
    )

    print(
        f"[FAILURE] Stopping {WORKER_1}"
    )

    run([
        "docker",
        "stop",
        "-t",
        "0",
        FAILED_CONTAINER
    ])

    print(
        f"[TIME] Failure timestamp: "
        f"{failure_timestamp}"
    )

    return (
        t_failure,
        failure_timestamp
    )


# ============================================================
# FAILOVER MONITOR
# ============================================================

def wait_for_failover(
    original_pod,
    t_failure
):

    print()
    print(
        "[WAIT] Waiting for Tuned failover..."
    )

    t_detect = None

    t_replacement = None

    t_recovery = None

    replacement_pod = None

    replacement_node = None

    deadline = (
        time.monotonic()
        + FAILOVER_TIMEOUT
    )

    while time.monotonic() < deadline:

        now_ns = (
            time.monotonic_ns()
        )

        # ----------------------------------------------------
        # Node failure detected
        # ----------------------------------------------------

        if t_detect is None:

            if not node_ready(WORKER_1):

                t_detect = now_ns

                detection_delay = (
                    (
                        t_detect
                        - t_failure
                    )
                    / 1_000_000_000
                )

                print()
                print(
                    "[DETECTED] Worker 1 NotReady"
                )

                print(
                    f"           Detection delay: "
                    f"{detection_delay:.3f} s"
                )

        # ----------------------------------------------------
        # Find replacement Pod
        # ----------------------------------------------------

        pods = get_workload_pods()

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

            # Replacement = Pod baru,
            # bukan original Pod,
            # dan ditempatkan di Worker 2 / 3.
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

                if t_replacement is None:

                    t_replacement = (
                        now_ns
                    )

                    replacement_pod = (
                        pod_name
                    )

                    replacement_node = (
                        node
                    )

                    replacement_delay = (
                        (
                            t_replacement
                            - t_failure
                        )
                        / 1_000_000_000
                    )

                    print()
                    print(
                        "[REPLACEMENT] New Pod scheduled"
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
                        f"{replacement_delay:.3f} s"
                    )

                # --------------------------------------------
                # Recovery = replacement Pod Ready
                # --------------------------------------------

                if pod_ready(pod):

                    t_recovery = (
                        time.monotonic_ns()
                    )

                    break

        if t_recovery is not None:
            break

        time.sleep(
            POLL_INTERVAL
        )

    if t_recovery is None:

        raise TimeoutError(
            "Tuned failover did not recover "
            f"within {FAILOVER_TIMEOUT} seconds."
        )

    # ========================================================
    # CALCULATE RESULTS
    # ========================================================

    if t_detect is not None:

        detection_delay = (
            (
                t_detect
                - t_failure
            )
            / 1_000_000_000
        )

    else:
        detection_delay = None

    replacement_delay = (
        (
            t_replacement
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

    print()
    print("=" * 60)
    print("TUNED RECOVERY COMPLETE")
    print("=" * 60)

    print(
        f"Original Pod      : {original_pod}"
    )

    print(
        f"Replacement Pod   : {replacement_pod}"
    )

    print(
        f"Replacement Node  : {replacement_node}"
    )

    if detection_delay is not None:

        print(
            f"Detection Delay   : "
            f"{detection_delay:.3f} s"
        )

    print(
        f"Replacement Delay : "
        f"{replacement_delay:.3f} s"
    )

    print(
        f"Failover Delay    : "
        f"{failover_delay:.3f} s"
    )

    print("=" * 60)

    return {
        "replacement_pod":
            replacement_pod,

        "replacement_node":
            replacement_node,

        "detection_delay_s":
            detection_delay,

        "replacement_delay_s":
            replacement_delay,

        "failover_delay_s":
            failover_delay
    }


# ============================================================
# CSV
# ============================================================

def save_result(
    original_pod,
    failure_timestamp,
    result
):

    os.makedirs(
        "results/raw",
        exist_ok=True
    )

    row = {
        "experiment":
            "k3s_tuned",

        "failure_timestamp":
            failure_timestamp,

        "original_pod":
            original_pod,

        "original_node":
            WORKER_1,

        "replacement_pod":
            result[
                "replacement_pod"
            ],

        "replacement_node":
            result[
                "replacement_node"
            ],

        "detection_delay_s":
            (
                round(
                    result[
                        "detection_delay_s"
                    ],
                    3
                )
                if
                result[
                    "detection_delay_s"
                ]
                is not None
                else ""
            ),

        "replacement_delay_s":
            round(
                result[
                    "replacement_delay_s"
                ],
                3
            ),

        "failover_delay_s":
            round(
                result[
                    "failover_delay_s"
                ],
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
    print(
        f"[CSV] Result saved to:"
    )

    print(
        f"      {RESULT_FILE}"
    )


# ============================================================
# RESTORE
# ============================================================

def restore_worker():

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

    wait_node_ready(
        WORKER_1
    )

    print(
        "[OK] Worker 1 restored."
    )


# ============================================================
# MAIN
# ============================================================

def main():

    original_pod = None

    failure_timestamp = None

    try:

        # ----------------------------------------------------
        # 1. Prepare
        # ----------------------------------------------------

        original_pod = (
            prepare_experiment()
        )

        print()
        print(
            "[STABLE] Waiting 5 seconds "
            "before failure..."
        )

        time.sleep(5)

        # ----------------------------------------------------
        # 2. Failure
        # ----------------------------------------------------

        (
            t_failure,
            failure_timestamp
        ) = inject_failure()

        # ----------------------------------------------------
        # 3. Recovery
        # ----------------------------------------------------

        result = (
            wait_for_failover(
                original_pod,
                t_failure
            )
        )

        # ----------------------------------------------------
        # 4. CSV
        # ----------------------------------------------------

        save_result(
            original_pod,
            failure_timestamp,
            result
        )

        print()
        print("✅ TUNED EXPERIMENT SUCCESS")

    except KeyboardInterrupt:

        print()
        print(
            "[STOP] Experiment interrupted."
        )

    except Exception as error:

        print()
        print(
            f"[ERROR] {error}"
        )

        raise

    finally:

        # Jangan sampai worker ditinggal mati.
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


if __name__ == "__main__":
    main()
