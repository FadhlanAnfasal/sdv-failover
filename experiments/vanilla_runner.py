import argparse
import csv
import json
import os
import statistics
import subprocess
import time
from datetime import datetime


CLUSTER_NAME = "sdv-cluster"
NAMESPACE = "sdv-vanilla"

MASTER = "k3d-sdv-cluster-server-0"

WORKER_1 = "k3d-sdv-cluster-agent-0"
WORKER_2 = "k3d-sdv-cluster-agent-1"
WORKER_3 = "k3d-sdv-cluster-agent-2"

FAILED_DOCKER_CONTAINER = WORKER_1

WORKLOAD_LABEL = "app=sdv-workload"

VANILLA_MANIFEST_DIR = "kubernetes/vanilla"

RAW_RESULT_FILE = "results/raw/vanilla_results.csv"
SUMMARY_RESULT_FILE = "results/processed/vanilla_summary.csv"

POLL_INTERVAL = 0.5

# Vanilla bisa menunggu beberapa menit.
FAILOVER_TIMEOUT = 600

NODE_READY_TIMEOUT = 120

WORKLOAD_READY_TIMEOUT = 120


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


def wait_for_api():
    print("Waiting for Kubernetes API...")

    deadline = time.monotonic() + 60

    while time.monotonic() < deadline:
        result = subprocess.run(
            ["kubectl", "get", "nodes"],
            text=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )

        if result.returncode == 0:
            print("Kubernetes API ready.")
            return

        time.sleep(2)

    raise RuntimeError(
        "Kubernetes API did not become ready."
    )


def node_ready(node_name):
    try:
        node = kubectl_json(
            [
                "get",
                "node",
                node_name,
                "-o",
                "json"
            ]
        )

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


def wait_node_ready(node_name, timeout=NODE_READY_TIMEOUT):

    print(
        f"Waiting for {node_name} to become Ready..."
    )

    deadline = (
        time.monotonic()
        + timeout
    )

    while time.monotonic() < deadline:

        if node_ready(node_name):

            print(
                f"{node_name} is Ready."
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
        data = kubectl_json(
            [
                "get",
                "pods",
                "-n",
                NAMESPACE,
                "-l",
                WORKLOAD_LABEL,
                "-o",
                "json"
            ]
        )

    except subprocess.CalledProcessError:
        return []

    return data.get(
        "items",
        []
    )


def wait_initial_workload():

    print(
        "Waiting for initial workload "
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
                and pod_ready(pod)
            ):

                pod_name = (
                    pod["metadata"]["name"]
                )

                print(
                    f"Initial workload Ready:"
                )

                print(
                    f"  Pod  : {pod_name}"
                )

                print(
                    f"  Node : {node}"
                )

                return pod_name

        time.sleep(1)

    raise RuntimeError(
        "No READY workload Pod found "
        "on Worker 1."
    )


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


def label_nodes():

    commands = [
        [
            "kubectl",
            "label",
            "node",
            WORKER_1,
            "sdv-role=worker-1",
            "--overwrite"
        ],
        [
            "kubectl",
            "label",
            "node",
            WORKER_2,
            "sdv-role=worker-2",
            "--overwrite"
        ],
        [
            "kubectl",
            "label",
            "node",
            WORKER_3,
            "sdv-role=worker-3",
            "--overwrite"
        ],
    ]

    for command in commands:
        run(command)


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


def prepare_trial():

    print()
    print(
        "======================================"
    )

    print(
        "PREPARING VANILLA TRIAL"
    )

    print(
        "======================================"
    )

    # Pastikan seluruh cluster hidup.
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

    # Pastikan worker yang mungkin sebelumnya mati
    # sudah hidup lagi.
    subprocess.run(
        [
            "docker",
            "start",
            WORKER_1
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL
    )

    subprocess.run(
        [
            "docker",
            "start",
            WORKER_2
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL
    )

    subprocess.run(
        [
            "docker",
            "start",
            WORKER_3
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL
    )

    wait_all_nodes_ready()

    label_nodes()

    uncordon_all()

    delete_namespace()

    # Tutup Worker 2 dan 3 dari scheduler
    # agar workload awal pasti di Worker 1.
    run(
        [
            "kubectl",
            "cordon",
            WORKER_2
        ]
    )

    run(
        [
            "kubectl",
            "cordon",
            WORKER_3
        ]
    )

    # Deploy Vanilla.
    run(
        [
            "kubectl",
            "apply",
            "-f",
            VANILLA_MANIFEST_DIR
        ]
    )

    original_pod = (
        wait_initial_workload()
    )

    # Setelah workload sudah di Worker 1,
    # buka Worker 2/3 sebagai target failover.
    run(
        [
            "kubectl",
            "uncordon",
            WORKER_2
        ]
    )

    run(
        [
            "kubectl",
            "uncordon",
            WORKER_3
        ]
    )

    return original_pod


def inject_failure():

    print()
    print(
        "Injecting Worker 1 failure..."
    )

    failure_timestamp = (
        datetime.now()
        .astimezone()
        .isoformat(
            timespec="milliseconds"
        )
    )

    t_failure = (
        time.monotonic_ns()
    )

    run(
        [
            "docker",
            "stop",
            "-t",
            "0",
            FAILED_DOCKER_CONTAINER
        ]
    )

    print(
        f"T_failure = {failure_timestamp}"
    )

    return (
        t_failure,
        failure_timestamp
    )


def wait_for_failover(
    original_pod,
    t_failure
):

    print()
    print(
        "Waiting for K3s Vanilla failover..."
    )

    t_detect = None
    t_replacement_seen = None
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

        # T_detect:
        # kapan Kubernetes API melihat Worker 1
        # sudah bukan Ready.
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
                    "[DETECTED]"
                )

                print(
                    "Worker 1 became NotReady."
                )

                print(
                    "Detection delay: "
                    f"{detection_delay:.3f} s"
                )

        pods = get_workload_pods()

        for pod in pods:

            pod_name = (
                pod
                .get(
                    "metadata",
                    {}
                )
                .get("name")
            )

            node = (
                pod
                .get(
                    "spec",
                    {}
                )
                .get("nodeName")
            )

            deleting = (
                pod
                .get(
                    "metadata",
                    {}
                )
                .get("deletionTimestamp")
                is not None
            )

            # Cari replacement Pod,
            # yaitu Pod selain original yang
            # dijadwalkan ke Worker 2/3.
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

                if t_replacement_seen is None:

                    t_replacement_seen = (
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
                            t_replacement_seen
                            - t_failure
                        )
                        / 1_000_000_000
                    )

                    print()
                    print(
                        "[REPLACEMENT CREATED]"
                    )

                    print(
                        f"Pod  : "
                        f"{replacement_pod}"
                    )

                    print(
                        f"Node : "
                        f"{replacement_node}"
                    )

                    print(
                        "Replacement delay: "
                        f"{replacement_delay:.3f} s"
                    )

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
            "Vanilla recovery did not finish "
            f"within {FAILOVER_TIMEOUT} seconds."
        )

    detection_delay = (
        (
            t_detect
            - t_failure
        )
        / 1_000_000_000
        if t_detect
        else None
    )

    replacement_delay = (
        (
            t_replacement_seen
            - t_failure
        )
        / 1_000_000_000
        if t_replacement_seen
        else None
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
        "======================================"
    )

    print(
        "VANILLA RECOVERY COMPLETE"
    )

    print(
        "======================================"
    )

    print(
        f"Replacement Pod  : "
        f"{replacement_pod}"
    )

    print(
        f"Replacement Node : "
        f"{replacement_node}"
    )

    print(
        f"Detection Delay  : "
        f"{detection_delay:.3f} s"
    )

    print(
        f"Replacement Delay: "
        f"{replacement_delay:.3f} s"
    )

    print(
        f"Failover Delay   : "
        f"{failover_delay:.3f} s"
    )

    print(
        "======================================"
    )

    return {
        "detection_delay_s":
            detection_delay,

        "replacement_delay_s":
            replacement_delay,

        "failover_delay_s":
            failover_delay,

        "replacement_pod":
            replacement_pod,

        "replacement_node":
            replacement_node
    }


def restore_worker():

    print()
    print(
        "Restoring Worker 1..."
    )

    subprocess.run(
        [
            "docker",
            "start",
            WORKER_1
        ],
        check=True
    )

    wait_node_ready(
        WORKER_1
    )


def save_raw_results(results):

    os.makedirs(
        "results/raw",
        exist_ok=True
    )

    fieldnames = [
        "trial",
        "failure_timestamp",
        "original_pod",
        "original_node",
        "replacement_pod",
        "replacement_node",
        "detection_delay_s",
        "replacement_delay_s",
        "failover_delay_s"
    ]

    with open(
        RAW_RESULT_FILE,
        "w",
        newline=""
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=fieldnames
        )

        writer.writeheader()

        writer.writerows(
            results
        )


def save_summary(results):

    os.makedirs(
        "results/processed",
        exist_ok=True
    )

    delays = [
        result["failover_delay_s"]
        for result in results
    ]

    detection_delays = [
        result["detection_delay_s"]
        for result in results
        if result["detection_delay_s"]
        is not None
    ]

    summary = {
        "mode":
            "k3s_vanilla",

        "trials":
            len(results),

        "mean_failover_delay_s":
            statistics.mean(delays),

        "min_failover_delay_s":
            min(delays),

        "max_failover_delay_s":
            max(delays),

        "stddev_failover_delay_s":
            (
                statistics.stdev(delays)
                if len(delays) > 1
                else 0.0
            ),

        "mean_detection_delay_s":
            (
                statistics.mean(
                    detection_delays
                )
                if detection_delays
                else ""
            )
    }

    with open(
        SUMMARY_RESULT_FILE,
        "w",
        newline=""
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=list(
                summary.keys()
            )
        )

        writer.writeheader()

        writer.writerow(
            summary
        )


def main():

    parser = argparse.ArgumentParser(
        description=(
            "Run automated K3s "
            "Vanilla failover experiments."
        )
    )

    parser.add_argument(
        "--trials",
        type=int,
        default=3,
        help="Number of trials"
    )

    args = parser.parse_args()

    results = []

    print()
    print(
        "======================================"
    )

    print(
        "K3s VANILLA FAILOVER EXPERIMENT"
    )

    print(
        f"Trials: {args.trials}"
    )

    print(
        "======================================"
    )

    try:

        for trial in range(
            1,
            args.trials + 1
        ):

            print()
            print()
            print(
                "######################################"
            )

            print(
                f"TRIAL {trial}/{args.trials}"
            )

            print(
                "######################################"
            )

            original_pod = (
                prepare_trial()
            )

            # Sedikit stabilisasi sebelum failure.
            print(
                "Workload stable. "
                "Waiting 5 seconds..."
            )

            time.sleep(5)

            (
                t_failure,
                failure_timestamp
            ) = inject_failure()

            result = wait_for_failover(
                original_pod,
                t_failure
            )

            row = {
                "trial":
                    trial,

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
                    round(
                        result[
                            "detection_delay_s"
                        ],
                        3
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

            results.append(
                row
            )

            # Save setiap trial.
            # Kalau script berhenti di tengah,
            # hasil trial sebelumnya tetap ada.
            save_raw_results(
                results
            )

            restore_worker()

            print(
                f"Trial {trial} completed."
            )

            print(
                "Result:"
            )

            print(
                f"  Detection : "
                f"{row['detection_delay_s']} s"
            )

            print(
                f"  Failover  : "
                f"{row['failover_delay_s']} s"
            )

            if (
                trial
                < args.trials
            ):

                print(
                    "Waiting 5 seconds "
                    "before next trial..."
                )

                time.sleep(5)

    finally:

        # Jangan tinggalkan Worker 1 mati
        # kalau script error / Ctrl+C.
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

    if results:

        save_raw_results(
            results
        )

        save_summary(
            results
        )

        print()
        print(
            "======================================"
        )

        print(
            "ALL VANILLA TRIALS COMPLETE"
        )

        print(
            "======================================"
        )

        print(
            f"Raw results:"
        )

        print(
            f"  {RAW_RESULT_FILE}"
        )

        print(
            f"Summary:"
        )

        print(
            f"  {SUMMARY_RESULT_FILE}"
        )

        print(
            "======================================"
        )


if __name__ == "__main__":
    main()
