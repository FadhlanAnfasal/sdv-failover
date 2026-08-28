import csv
import json
import os
import subprocess
import time
from datetime import datetime


NAMESPACE = "sdv-vanilla"

FAILED_NODE = (
    "k3d-sdv-cluster-agent-0"
)

FAILED_CONTAINER = (
    "k3d-sdv-cluster-agent-0"
)

LABEL = "app=sdv-workload"

POLL_INTERVAL = 0.2

TIMEOUT = 900


def run(command):
    return subprocess.run(
        command,
        check=True,
        text=True,
        capture_output=True
    )


def kubectl_json(args):

    result = run(
        ["kubectl"] + args
    )

    return json.loads(
        result.stdout
    )


def pod_ready(pod):

    for condition in (
        pod.get(
            "status",
            {}
        ).get(
            "conditions",
            []
        )
    ):

        if (
            condition.get("type") == "Ready"
            and
            condition.get("status") == "True"
        ):

            return True

    return False


def get_workload_pods():

    return kubectl_json(
        [
            "get",
            "pods",
            "-n",
            NAMESPACE,
            "-l",
            LABEL,
            "-o",
            "json"
        ]
    )["items"]


def node_is_ready():

    node = kubectl_json(
        [
            "get",
            "node",
            FAILED_NODE,
            "-o",
            "json"
        ]
    )

    for condition in (
        node["status"]["conditions"]
    ):

        if (
            condition["type"]
            == "Ready"
        ):

            return (
                condition["status"]
                == "True"
            )

    return False


def main():

    pods = get_workload_pods()

    initial = [
        pod
        for pod in pods

        if (
            pod["spec"].get(
                "nodeName"
            )
            == FAILED_NODE
            and pod_ready(pod)
        )
    ]

    if not initial:

        raise RuntimeError(
            "No READY workload Pod "
            "found on Worker 1."
        )

    original_pod = (
        initial[0]["metadata"]["name"]
    )

    print(
        f"Original Pod: {original_pod}"
    )

    print(
        f"Original Node: {FAILED_NODE}"
    )

    print()
    print(
        "Injecting Worker 1 failure..."
    )

    subprocess.run(
        [
            "docker",
            "stop",
            "-t",
            "0",
            FAILED_CONTAINER
        ],
        check=True
    )

    failure_wall_time = (
        datetime.now()
        .astimezone()
        .isoformat()
    )

    t_failure = (
        time.monotonic_ns()
    )

    print(
        f"T_failure: {failure_wall_time}"
    )

    t_detect = None
    t_new_pod = None
    t_recovery = None

    replacement_pod = None
    replacement_node = None

    deadline = (
        time.monotonic()
        + TIMEOUT
    )

    while (
        time.monotonic()
        < deadline
    ):

        now = time.monotonic_ns()

        if (
            t_detect is None
            and not node_is_ready()
        ):

            t_detect = now

            print(
                "Kubernetes detected "
                "Worker 1 failure."
            )

        pods = get_workload_pods()

        for pod in pods:

            node = (
                pod["spec"].get(
                    "nodeName"
                )
            )

            deleting = (
                pod["metadata"].get(
                    "deletionTimestamp"
                )
                is not None
            )

            if (
                node
                and node != FAILED_NODE
                and not deleting
            ):

                if t_new_pod is None:

                    t_new_pod = now

                    replacement_pod = (
                        pod[
                            "metadata"
                        ]["name"]
                    )

                    replacement_node = node

                    print(
                        "Replacement Pod: "
                        f"{replacement_pod}"
                    )

                    print(
                        "Replacement Node: "
                        f"{replacement_node}"
                    )

                if pod_ready(pod):

                    t_recovery = now

                    break

        if t_recovery is not None:
            break

        time.sleep(
            POLL_INTERVAL
        )

    if t_recovery is None:

        raise TimeoutError(
            "Recovery did not finish "
            f"within {TIMEOUT} seconds."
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

    pod_creation_delay = (
        (
            t_new_pod
            - t_failure
        )
        / 1_000_000_000
        if t_new_pod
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
        "=============================="
    )

    print(
        "K3s VANILLA RESULT"
    )

    print(
        "=============================="
    )

    print(
        "Detection delay: "
        f"{detection_delay:.3f} s"
    )

    print(
        "Replacement created: "
        f"{pod_creation_delay:.3f} s"
    )

    print(
        "Failover delay: "
        f"{failover_delay:.3f} s"
    )

    print(
        "=============================="
    )

    os.makedirs(
        "results/raw",
        exist_ok=True
    )

    result_file = (
        "results/raw/"
        "vanilla_single.csv"
    )

    file_exists = os.path.exists(
        result_file
    )

    with open(
        result_file,
        "a",
        newline=""
    ) as file:

        writer = csv.writer(
            file
        )

        if not file_exists:

            writer.writerow(
                [
                    "failure_time",
                    "original_pod",
                    "original_node",
                    "replacement_pod",
                    "replacement_node",
                    "detection_delay_s",
                    "pod_creation_delay_s",
                    "failover_delay_s"
                ]
            )

        writer.writerow(
            [
                failure_wall_time,
                original_pod,
                FAILED_NODE,
                replacement_pod,
                replacement_node,
                detection_delay,
                pod_creation_delay,
                failover_delay
            ]
        )

    print(
        f"Result saved to "
        f"{result_file}"
    )

    print()
    print(
        "Restoring Worker 1..."
    )

    subprocess.run(
        [
            "docker",
            "start",
            FAILED_CONTAINER
        ],
        check=True
    )


if __name__ == "__main__":
    main()
