Container-Based Fail-Operational SDV Simulation

Software-based replication and adaptation of the paper:

Container-Based Fail-Operational System Architecture for Software-Defined Vehicles
Changjo Cho, Hamin An, Jangho Shin, and Jong-Chan Kim
IEEE Embedded Systems Letters, Vol. 17, No. 5, October 2025.

This repository implements a fail-operational Software-Defined Vehicle (SDV) testbed using SUMO, TraCI, Python, Docker, K3s/k3d, and Kubernetes.

The original paper evaluates failover on NVIDIA Jetson platforms using Ethernet cameras and ROS-based heartbeat signals. This project reproduces the same core failover concepts in a software-only environment, using SUMO as the virtual vehicle/sensor workload and k3d as the local K3s cluster.

1. Project Goals

The project evaluates four failover strategies:

K3s Vanilla

K3s Tuned

Sensor-Triggered Failover (STF)

STF + Warm Standby

The main objective is to compare how quickly the system can restore the SDV workload after the primary worker node fails.

The experiments use the same general failure scenario:

Worker 1 ACTIVE
      |
      X  failure
      |
      v
Failover mechanism
      |
      v
Worker 2 / Worker 3
      |
      v
Workload available again

2. Important Note About This Replication

This repository is a software-based replication/adaptation, not a hardware-identical reproduction of the original paper.

Original paper

The original work uses:

NVIDIA Jetson AGX Orin as the master

NVIDIA Jetson Orin Nano workers

Ethernet cameras

ROS

K3s

real sensor-derived heartbeat signals

This project

This implementation uses:

Ubuntu / WSL

Docker

k3d

K3s

Kubernetes

SUMO / SUMO-GUI

TraCI

Python

FastAPI

UDP heartbeat messages

SUMO replaces the physical vehicle/sensor environment, while the heartbeat and Watchdog reproduce the failover control concept in software.

Therefore, measured failover times in this repository are not expected to be identical to the values reported in the paper.

3. System Architecture

The simulated SDV workload follows this flow:

+------------------+
|      SUMO        |
| Virtual Vehicle  |
+--------+---------+
         |
         | TraCI
         v
+------------------+
| TraCI Reader     |
| Python           |
+--------+---------+
         |
         | HTTP
         v
+------------------+
| SDV Workload     |
| FastAPI Service  |
| Kubernetes Pod   |
+--------+---------+
         |
         | Vehicle state
         v
+------------------+
| Heartbeat        |
| Publisher        |
+--------+---------+
         |
         | UDP heartbeat
         v
+------------------+
| Watchdog         |
| Master Node      |
+--------+---------+
         |
         | Recovery action
         v
+------------------+
| K3s / Kubernetes |
| Failover         |
+------------------+

4. K3s Cluster Topology

The local K3s cluster is created using k3d.

k3d-sdv-cluster-server-0
└── Master / Watchdog

k3d-sdv-cluster-agent-0
└── Worker 1 / Primary

k3d-sdv-cluster-agent-1
└── Worker 2 / Failover worker

k3d-sdv-cluster-agent-2
└── Worker 3 / Failover / Warm Standby

Node labels:

server-0 -> sdv-role=master
agent-0  -> sdv-role=worker-1
agent-1  -> sdv-role=worker-2
agent-2  -> sdv-role=worker-3

5. Repository Structure

sdv-failover/
├── README.md
├── requirements.txt
├── compose.yaml
├── .gitignore
├── .dockerignore
│
├── sumo/
│   ├── network/
│   ├── routes/
│   └── simulation.sumocfg
│
├── src/
│   ├── vehicle_service/
│   │   ├── app.py
│   │   └── traci_reader.py
│   │
│   ├── heartbeat/
│   │   ├── publisher.py
│   │   └── runner.py
│   │
│   └── watchdog/
│       └── watchdog.py
│
├── docker/
│   ├── vehicle-service.Dockerfile
│   ├── heartbeat.Dockerfile
│   ├── watchdog.Dockerfile
│   └── requirements/
│
├── kubernetes/
│   ├── base/
│   ├── vanilla/
│   ├── tuned/
│   ├── stf/
│   └── warm-standby/
│
├── experiments/
│   ├── vanilla_runner.py
│   ├── tuned_runner.py
│   ├── stf_runner.py
│   └── warm_standby_runner.py
│
├── results/
│   ├── raw/
│   ├── processed/
│   └── plots/
│
├── scripts/
│   ├── create-cluster.sh
│   └── import-images.sh
│
└── docs/

The exact contents may evolve as the project is extended.

6. Requirements

Recommended environment:

Ubuntu / WSL2

Python 3.10+

Docker

kubectl

k3d

SUMO

SUMO-GUI

Git

Check installed tools:

python3 --version
docker --version
kubectl version --client
k3d version
sumo --version
sumo-gui --version
git --version

7. Python Environment

Create a virtual environment:

python3 -m venv venv

Activate it:

source venv/bin/activate

Install Python dependencies:

pip install -r requirements.txt

If the local SUMO installation requires SUMO_HOME:

export SUMO_HOME=/usr/share/sumo

To make it persistent:

echo 'export SUMO_HOME=/usr/share/sumo' >> ~/.bashrc
source ~/.bashrc

8. SUMO Simulation

The SUMO scenario contains:

one primary simulated SDV (ego_vehicle)

multiple traffic vehicles

a simple road network

TraCI-based state extraction

Run the SUMO/TraCI integration:

source venv/bin/activate
python -m src.vehicle_service.traci_reader

Typical state information includes:

vehicle_id
simulation_time
speed
lane
position
x
y

Example:

Vehicle: ego_vehicle
Speed: 19.88 m/s
Lane: e1_0
Position: 446.91 m

9. Vehicle Service

The SDV workload is implemented using FastAPI.

Main endpoints:

GET  /
GET  /health
POST /vehicle-state
GET  /vehicle-state

Health check:

curl http://localhost:8000/health

Expected response:

{
  "status": "healthy"
}

Latest vehicle state:

curl -s http://localhost:8000/vehicle-state | python3 -m json.tool

10. Build Docker Images

Build the workload:

docker build \
  -t sdv-workload:local \
  -f docker/vehicle-service.Dockerfile .

Build heartbeat:

docker build \
  -t heartbeat:local \
  -f docker/heartbeat.Dockerfile .

Build Watchdog:

docker build \
  -t watchdog:local \
  -f docker/watchdog.Dockerfile .

Check images:

docker images | grep -E 'sdv-workload|heartbeat|watchdog'

11. Create the K3s Cluster

Create one server and three workers:

k3d cluster create sdv-cluster \
  --servers 1 \
  --agents 3

Check nodes:

kubectl get nodes

Apply labels:

kubectl label node \
  k3d-sdv-cluster-server-0 \
  sdv-role=master \
  --overwrite

kubectl label node \
  k3d-sdv-cluster-agent-0 \
  sdv-role=worker-1 \
  --overwrite

kubectl label node \
  k3d-sdv-cluster-agent-1 \
  sdv-role=worker-2 \
  --overwrite

kubectl label node \
  k3d-sdv-cluster-agent-2 \
  sdv-role=worker-3 \
  --overwrite

Verify:

kubectl get nodes --show-labels

12. Import Docker Images into k3d

k3d image import \
  sdv-workload:local \
  -c sdv-cluster

k3d image import \
  heartbeat:local \
  -c sdv-cluster

k3d image import \
  watchdog:local \
  -c sdv-cluster

13. Experiment 1 — K3s Vanilla

Objective

Measure failover using default K3s/Kubernetes behavior.

No custom Watchdog, heartbeat-triggered recovery, warm standby, or shortened failover configuration is used.

Flow:

Worker 1 fails
      |
      v
K3s detects node failure
      |
      v
Default grace / eviction behavior
      |
      v
Replacement Pod scheduled
      |
      v
Application Ready

Run:

source venv/bin/activate
python experiments/vanilla_runner.py --trials 1

Output:

results/raw/vanilla_results.csv

The default configuration is expected to be the slowest because Kubernetes waits through conservative failure detection and eviction behavior before replacing the workload.

14. Experiment 2 — K3s Tuned

Objective

Evaluate whether shorter Kubernetes failover-related grace/eviction settings reduce recovery time.

This project uses shortened Pod toleration/eviction behavior as an adaptation of the paper's K3s Tuned scenario.

Example:

tolerations:
  - key: "node.kubernetes.io/not-ready"
    operator: "Exists"
    effect: "NoExecute"
    tolerationSeconds: 10

  - key: "node.kubernetes.io/unreachable"
    operator: "Exists"
    effect: "NoExecute"
    tolerationSeconds: 10

The value 10 seconds is a project configuration choice. The original paper describes tuning grace-period-related parameters but does not provide this exact value.

Flow:

Worker 1 fails
      |
      v
K3s detects node failure
      |
      v
Shorter eviction/toleration
      |
      v
Replacement Pod scheduled
      |
      v
Application Ready

Run:

source venv/bin/activate
python experiments/tuned_runner.py

Output:

results/raw/tuned_results.csv

15. Experiment 3 — Sensor-Triggered Failover (STF)

Objective

Avoid waiting for the default Kubernetes node-failure recovery path by detecting worker failure from a heartbeat signal.

The heartbeat publisher sends liveness information to the Watchdog.

SUMO / vehicle state
        |
        v
Heartbeat Publisher
        |
        | UDP
        v
Watchdog on Master

When Worker 1 fails:

Worker 1 failure
      |
      v
Heartbeat disappears
      |
      v
Watchdog timeout
      |
      v
Force-delete workload Pod
      |
      v
ReplicaSet creates replacement
      |
      v
Worker 2 / Worker 3
      |
      v
Application Ready

The Watchdog uses Kubernetes API access through an in-cluster ServiceAccount and RBAC permissions.

Run:

source venv/bin/activate
python experiments/stf_runner.py

The runner automatically:

deploys the STF environment

starts port forwarding

starts SUMO/TraCI

waits for heartbeat

stops Worker 1

detects the Watchdog recovery action

waits for a replacement workload

saves the timing result

Output:

results/raw/stf_results.csv

Main metrics:

watchdog_detection_delay_s
pod_delete_request_delay_s
replacement_schedule_delay_s
failover_delay_s

16. Experiment 4 — STF + Warm Standby

Objective

Remove Pod creation and application startup delay by preparing a standby workload before the primary worker fails.

Initial state:

                  MASTER
                +----------+
                | Watchdog |
                +----+-----+
                     |
                  heartbeat
                     |
                     v

Worker 1                          Worker 3
+-------------+                   +-------------+
| ACTIVE      |                   | STANDBY     |
| 1/1 Running |                   | 1/1 Running |
+-------------+                   +-------------+

The standby Pod is already alive and initialized but is not initially selected by the service.

Initial Service selector:

failover-state=active

After Worker 1 fails:

Worker 1 failure
      |
      v
Heartbeat disappears
      |
      v
Watchdog detects failure
      |
      v
Emergency failover
      |
      v
Service selector
active -> standby
      |
      v
Existing standby Pod receives traffic

Unlike Experiment 3:

No new standby Pod creation
No ContainerCreating delay
No application reinitialization

The software-only implementation uses a Kubernetes Service selector switch as the emergency activation mechanism.

Run:

source venv/bin/activate
python experiments/warm_standby_runner.py

Output:

results/raw/warm_standby_results.csv

Main metrics:

watchdog_detection_delay_s
service_switch_delay_s
warm_activation_delay_s
failover_delay_s

The runner also verifies that the standby Pod retains the same Kubernetes UID before and after failover, demonstrating that the standby was not recreated during recovery.

17. Watchdog Recovery Modes

The same Watchdog implementation supports two recovery strategies.

STF

RECOVERY_MODE=delete

Behavior:

Heartbeat failure
      |
      v
Force-delete failed workload
      |
      v
Kubernetes creates replacement

Warm Standby

RECOVERY_MODE=warm-standby

Behavior:

Heartbeat failure
      |
      v
Find Ready standby Pod
      |
      v
Patch Service selector
      |
      v
Existing standby takes over

This allows Experiments 3 and 4 to share the same Watchdog code.

18. Failure Injection

Worker failure is simulated by immediately stopping the k3d worker container.

Example:

docker stop -t 0 \
  k3d-sdv-cluster-agent-0

Restore Worker 1:

docker start \
  k3d-sdv-cluster-agent-0

Check cluster state:

kubectl get nodes

The automated experiment runners perform these actions automatically and restore Worker 1 during cleanup.

19. Experiment Results

Raw results are stored in:

results/raw/

Expected files:

vanilla_results.csv
tuned_results.csv
stf_results.csv
warm_standby_results.csv

The primary metric used for comparison is:

failover_delay_s

This represents the elapsed time between failure injection and the experiment-specific recovery condition.

A comparison file may be created under:

results/processed/comparison.csv

Recommended structure:

experiment,failover_delay_s
k3s_vanilla,<measured value>
k3s_tuned,<measured value>
stf,<measured value>
stf_warm_standby,<measured value>

Do not replace project measurements with the values reported by the original paper.

20. Interpretation of the Four Experiments

Conceptually:

K3s Vanilla
    |
    | Default recovery
    v
Slowest

K3s Tuned
    |
    | Shorter failover-related timing
    v
Faster than Vanilla

STF
    |
    | Heartbeat + Watchdog
    | Force-delete workload
    v
Avoids long Kubernetes grace-period wait

STF + Warm Standby
    |
    | Heartbeat + Watchdog
    | Standby already initialized
    | Service switches to existing Pod
    v
Avoids Pod/container startup during takeover

The exact numerical ordering depends on the local machine, k3d, WSL, Docker, scheduling, and heartbeat parameters.

21. Differences From the Original Paper

Aspect

Original Paper

This Repository

Vehicle platform

Physical SDV testbed

SUMO simulation

Compute

NVIDIA Jetson devices

Local k3d containers

Sensors

Ethernet cameras

SUMO vehicle state

Middleware

ROS

HTTP + UDP

Heartbeat

Camera-triggered

Simulation/state-triggered

Cluster

Physical K3s nodes

k3d K3s cluster

Failure

Network/hardware failure

k3d worker container stopped

Warm activation

Emergency ROS signal

Kubernetes Service selector switch

Workload

Pose/lane applications

FastAPI SDV workload

The goal is to preserve the failover architecture and experiment logic, not reproduce the original hardware environment exactly.

22. Paper Results for Context

The original paper reports average failover delays from 30 experimental runs.

For pose estimation:

K3s Vanilla      ~350 s
K3s Tuned         ~24 s
STF                ~5.8 s
STF + Warm         ~0.75 s

For lane detection:

K3s Vanilla      ~345 s
K3s Tuned         ~19 s
STF                ~3.8 s
STF + Warm         ~0.6 s

These values are included only as reference context.

Results generated by this repository should be interpreted independently because the hardware, workload, heartbeat implementation, and simulation environment are different.

23. Useful Debugging Commands

Check nodes:

kubectl get nodes

Check all experiment Pods:

kubectl get pods -A -o wide

Check a namespace:

kubectl get pods -n sdv-stf -o wide

Watch Pods:

kubectl get pods -n sdv-stf -o wide -w

Watch nodes:

kubectl get nodes -w

Watch Watchdog logs:

kubectl logs \
  -n sdv-stf \
  deployment/watchdog \
  -f

Warm Standby Watchdog:

kubectl logs \
  -n sdv-warm \
  deployment/watchdog \
  -f

Check service selector:

kubectl get service sdv-workload \
  -n sdv-warm \
  -o jsonpath='{.spec.selector}'

Check Service endpoints:

kubectl get endpoints \
  -n sdv-warm \
  sdv-workload

Check Docker/k3d containers:

docker ps -a

Check port 8000:

ss -ltnp | grep :8000

24. Resetting the Environment

Restore the cluster:

k3d cluster start sdv-cluster

Restore Worker 1:

docker start \
  k3d-sdv-cluster-agent-0

Remove experiment namespaces:

kubectl delete namespace \
  sdv-vanilla \
  --ignore-not-found

kubectl delete namespace \
  sdv-tuned \
  --ignore-not-found

kubectl delete namespace \
  sdv-stf \
  --ignore-not-found

kubectl delete namespace \
  sdv-warm \
  --ignore-not-found

Check final state:

kubectl get nodes

25. Suggested Experiment Order

Run the experiments in this order:

1. K3s Vanilla
2. K3s Tuned
3. STF
4. STF + Warm Standby

This order makes the progression in failover mechanisms easier to observe:

Default K3s
    ↓
Tuned K3s
    ↓
External heartbeat detection
    ↓
Preinitialized redundancy

26. Git / Repository Cleanup

Before pushing the project:

find . -name ".gitkeep" -print

Check empty files:

find . -type f -empty -print

View the project tree:

tree -a \
  -I '.git|venv|.venv|__pycache__'

Check Git status:

git status

Recommended .gitignore entries:

venv/
.venv/
__pycache__/
*.pyc
.env
*.log
.vscode/
.idea/

Do not commit:

passwords

API tokens

kubeconfig credentials

.env secrets

Python virtual environments

generated cache files

27. Running All Experiments

Experiments can be executed individually.

Vanilla

python experiments/vanilla_runner.py --trials 1

Tuned

python experiments/tuned_runner.py

STF

python experiments/stf_runner.py

STF + Warm Standby

python experiments/warm_standby_runner.py

Each runner is designed to perform one proof-of-concept execution for this replication project.

28. Future Work

Possible extensions include:

multiple repeated trials and statistical analysis

automated comparison plots

configurable heartbeat timeout experiments

multiple simultaneous worker failures

workload priority / ASIL-aware failover

multi-application deployment

more realistic SUMO traffic scenarios

network fault injection instead of Docker container stop

resource overhead measurement

CPU and memory analysis of standby Pods

ROS/ROS2 integration

continuous end-to-end SUMO traffic during failover

automatic failback after Worker 1 recovery

alternative standby strategies

comparison between cold, warm, and hot standby

These extensions are intentionally separated from the initial replication implementation.

29. Reference

Cho, C., An, H., Shin, J., and Kim, J.-C.,
“Container-Based Fail-Operational System Architecture for Software-Defined Vehicles,”
IEEE Embedded Systems Letters, Vol. 17, No. 5, October 2025.

30. Disclaimer

This repository is intended for academic, educational, and experimental use.

The implementation is a software-based adaptation of the fail-operational architecture described in the referenced paper. It does not reproduce the original hardware testbed, and it should not be interpreted as a production automotive safety system.
