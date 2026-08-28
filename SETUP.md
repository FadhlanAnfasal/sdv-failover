Cara Menjalankan Project SDV Failover

Dokumen ini menjelaskan cara menjalankan project SDV Failover setelah source code sudah tersedia di komputer.

Project ini menggunakan:

Ubuntu / WSL

Python

SUMO / SUMO-GUI

TraCI

Docker

k3d / K3s

Kubernetes

FastAPI

UDP Heartbeat

Watchdog

Project memiliki empat skenario eksperimen:

K3s Vanilla

K3s Tuned

Sensor-Triggered Failover (STF)

STF + Warm Standby

1. Masuk ke Folder Project

Buka terminal Ubuntu / WSL, kemudian masuk ke repository:

cd ~/sdv-failover

Aktifkan Python virtual environment:

source venv/bin/activate

Jika berhasil, terminal biasanya akan menampilkan (venv).

Contoh:

(venv) user@computer:~/sdv-failover$

2. Pastikan Docker Berjalan

Cek Docker:

docker ps

Jika sebelumnya terdapat container dari Docker Compose yang masih berjalan, hentikan terlebih dahulu:

docker compose down

Hal ini penting untuk mencegah konflik port, terutama pada port 8000.

3. Jalankan Cluster K3s

Cluster pada project ini menggunakan k3d dengan konfigurasi:

1 Master
3 Worker

Jalankan cluster:

k3d cluster start sdv-cluster

Cek kondisi node:

kubectl get nodes

Kondisi normal:

k3d-sdv-cluster-server-0    Ready
k3d-sdv-cluster-agent-0     Ready
k3d-sdv-cluster-agent-1     Ready
k3d-sdv-cluster-agent-2     Ready

Semua node harus berada pada kondisi Ready sebelum eksperimen dijalankan.

Jika Worker 1 masih dalam kondisi mati akibat eksperimen sebelumnya, jalankan:

docker start k3d-sdv-cluster-agent-0

Kemudian cek kembali:

kubectl get nodes

4. Pastikan Label Node Benar

Project menggunakan label berikut:

server-0 -> sdv-role=master
agent-0  -> sdv-role=worker-1
agent-1  -> sdv-role=worker-2
agent-2  -> sdv-role=worker-3

Cek label:

kubectl get nodes --show-labels

Jika label belum tersedia, jalankan:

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

5. Build Docker Image

Bagian ini perlu dijalankan ketika:

project baru pertama kali dijalankan;

repository baru selesai di-clone;

source code berubah;

Docker image belum tersedia.

SDV Workload

docker build \
  -t sdv-workload:local \
  -f docker/vehicle-service.Dockerfile .

Heartbeat

docker build \
  -t heartbeat:local \
  -f docker/heartbeat.Dockerfile .

Watchdog

docker build \
  -t watchdog:local \
  -f docker/watchdog.Dockerfile .

Cek image:

docker images | grep -E 'sdv-workload|heartbeat|watchdog'

6. Import Docker Image ke k3d

Docker image pada host perlu di-import ke cluster k3d.

Jalankan:

k3d image import sdv-workload:local -c sdv-cluster

k3d image import heartbeat:local -c sdv-cluster

k3d image import watchdog:local -c sdv-cluster

Bagian ini perlu diulangi jika Docker image baru saja di-build ulang.
