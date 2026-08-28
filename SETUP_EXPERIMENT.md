Langkah Eksperimen Manual

Dokumen ini menjelaskan cara menjalankan setiap eksperimen secara manual pada project SDV Failover.

Dokumen ini berbeda dari runner otomatis. Tujuannya adalah menunjukkan proses yang sebenarnya dilakukan oleh sistem pada setiap skenario sehingga alur failover dapat dipahami dan diperiksa langkah demi langkah.

Eksperimen yang dibahas:

K3s Vanilla

K3s Tuned

Sensor-Triggered Failover (STF)

STF + Warm Standby

1. Persiapan Umum

Masuk ke folder project:

cd ~/sdv-failover

Aktifkan Python virtual environment:

source venv/bin/activate

Matikan Docker Compose lama jika masih aktif:

docker compose down

Jalankan cluster:

k3d cluster start sdv-cluster

Pastikan Worker 1 aktif:

docker start k3d-sdv-cluster-agent-0

Cek node:

kubectl get nodes

Kondisi yang diharapkan:

k3d-sdv-cluster-server-0    Ready
k3d-sdv-cluster-agent-0     Ready
k3d-sdv-cluster-agent-1     Ready
k3d-sdv-cluster-agent-2     Ready

Pastikan label node benar:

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

Pastikan Worker 2 dan Worker 3 tidak dalam kondisi cordon:

kubectl uncordon k3d-sdv-cluster-agent-1
kubectl uncordon k3d-sdv-cluster-agent-2

2. Eksperimen 1 — K3s Vanilla

Tujuan

Menguji failover menggunakan mekanisme default K3s/Kubernetes tanpa:

Watchdog

Heartbeat recovery

tuning eviction

warm standby

Alurnya:

Worker 1 gagal
      ↓
K3s mendeteksi node failure
      ↓
Grace period / eviction default
      ↓
Pod lama digantikan
      ↓
Pod baru dijadwalkan
      ↓
Workload kembali Ready

2.1 Bersihkan Eksperimen Sebelumnya

kubectl delete namespace sdv-vanilla --ignore-not-found
kubectl delete namespace sdv-tuned --ignore-not-found
kubectl delete namespace sdv-stf --ignore-not-found
kubectl delete namespace sdv-warm --ignore-not-found

2.2 Paksa Workload Awal ke Worker 1

Cordon Worker 2 dan Worker 3:

kubectl cordon k3d-sdv-cluster-agent-1
kubectl cordon k3d-sdv-cluster-agent-2

Deploy manifest Vanilla:

kubectl apply -f kubernetes/vanilla/

Cek Pod:

kubectl get pods -n sdv-vanilla -o wide

Kondisi yang diharapkan:

sdv-workload-xxxxx   1/1 Running   ...   k3d-sdv-cluster-agent-0

Workload harus berada di Worker 1.

2.3 Buka Worker Failover

Setelah workload berjalan di Worker 1:

kubectl uncordon k3d-sdv-cluster-agent-1
kubectl uncordon k3d-sdv-cluster-agent-2

Worker 2 dan Worker 3 sekarang tersedia sebagai target failover.

2.4 Tes SUMO dan Workload

Terminal 1:

kubectl port-forward \
  -n sdv-vanilla \
  service/sdv-workload \
  8000:8000

Terminal 2:

python -m src.vehicle_service.traci_reader

Terminal 3:

curl -s \
  http://localhost:8000/vehicle-state \
  | python3 -m json.tool

Jika data ego_vehicle muncul, jalur berikut telah berhasil:

SUMO
↓
TraCI
↓
SDV Workload

Setelah koneksi berhasil dibuktikan, SUMO dapat dihentikan untuk mempermudah pengamatan failover manual.

2.5 Monitor Node dan Pod

Terminal 1:

kubectl get nodes -w

Terminal 2:

kubectl get pods \
  -n sdv-vanilla \
  -o wide \
  -w

2.6 Simulasikan Worker 1 Gagal

Jalankan:

docker stop -t 0 \
  k3d-sdv-cluster-agent-0

Perhatikan node:

Worker 1
Ready
↓
NotReady

Pada Vanilla, Pod tidak langsung berpindah.

Kubernetes masih menunggu mekanisme grace period / eviction default.

2.7 Tunggu Replacement Pod

Monitor Pod hingga muncul Pod baru:

Pod lama
Worker 1

↓

Pod baru
Worker 2 / Worker 3

↓

Pending

↓

ContainerCreating

↓

1/1 Running

Jika replacement Pod sudah 1/1 Running, failover Vanilla berhasil.

2.8 Tes Workload Setelah Recovery

Jalankan kembali port-forward:

kubectl port-forward \
  -n sdv-vanilla \
  service/sdv-workload \
  8000:8000

Tes:

curl http://localhost:8000/health

Hasil yang diharapkan:

{"status":"healthy"}

2.9 Restore Worker 1

docker start \
  k3d-sdv-cluster-agent-0

Cek:

kubectl get nodes

Tunggu Worker 1 kembali Ready.

3. Eksperimen 2 — K3s Tuned

Tujuan

Menguji apakah failover Kubernetes menjadi lebih cepat setelah konfigurasi toleration / eviction dipersingkat.

Perbedaan utama:

Vanilla
→ mekanisme default Kubernetes

Tuned
→ toleration / eviction lebih pendek

Tidak menggunakan:

Watchdog

Heartbeat-triggered recovery

Warm Standby

3.1 Bersihkan Eksperimen Sebelumnya

kubectl delete namespace sdv-vanilla --ignore-not-found
kubectl delete namespace sdv-tuned --ignore-not-found

Pastikan Worker 1 aktif:

docker start \
  k3d-sdv-cluster-agent-0

Cek:

kubectl get nodes

3.2 Paksa Workload Awal ke Worker 1

kubectl cordon k3d-sdv-cluster-agent-1
kubectl cordon k3d-sdv-cluster-agent-2

Deploy:

kubectl apply \
  -f kubernetes/tuned/

Cek:

kubectl get pods \
  -n sdv-tuned \
  -o wide

Target:

sdv-workload-xxxxx
1/1 Running
k3d-sdv-cluster-agent-0

3.3 Buka Worker 2 dan Worker 3

kubectl uncordon k3d-sdv-cluster-agent-1
kubectl uncordon k3d-sdv-cluster-agent-2

3.4 Monitor Node dan Pod

Terminal 1:

kubectl get nodes -w

Terminal 2:

kubectl get pods \
  -n sdv-tuned \
  -o wide \
  -w

3.5 Simulasikan Failure

docker stop -t 0 \
  k3d-sdv-cluster-agent-0

Perhatikan perubahan:

Worker 1
Ready
↓
NotReady
↓
toleration / eviction lebih pendek
↓
Pod replacement
↓
Worker 2 / Worker 3
↓
1/1 Running

Recovery seharusnya lebih cepat daripada Vanilla.

3.6 Tes Service

Setelah replacement Pod Ready:

kubectl port-forward \
  -n sdv-tuned \
  service/sdv-workload \
  8000:8000

Terminal lain:

curl http://localhost:8000/health

Target:

{"status":"healthy"}

3.7 Restore Worker 1

docker start \
  k3d-sdv-cluster-agent-0

Cek:

kubectl get nodes

4. Eksperimen 3 — Sensor-Triggered Failover (STF)

Tujuan

Menggunakan heartbeat dan Watchdog agar recovery tidak menunggu mekanisme default node eviction Kubernetes.

Alur:

SUMO
↓
TraCI
↓
SDV Workload
↓
Heartbeat Publisher
↓
Watchdog

Ketika Worker 1 gagal:

Heartbeat hilang
↓
Watchdog mendeteksi failure
↓
Watchdog force-delete Pod
↓
Kubernetes membuat replacement
↓
Workload pindah ke Worker 2 / Worker 3

4.1 Bersihkan Eksperimen Sebelumnya

kubectl delete namespace sdv-tuned --ignore-not-found
kubectl delete namespace sdv-stf --ignore-not-found

Pastikan Worker 1 hidup:

docker start \
  k3d-sdv-cluster-agent-0

Cek:

kubectl get nodes

4.2 Paksa Initial Workload ke Worker 1

kubectl cordon k3d-sdv-cluster-agent-1
kubectl cordon k3d-sdv-cluster-agent-2

Deploy:

kubectl apply \
  -f kubernetes/stf/

Cek:

kubectl get pods \
  -n sdv-stf \
  -o wide

Kondisi yang diharapkan:

watchdog       1/1 Running   server-0
heartbeat      1/1 Running   agent-0
sdv-workload   1/1 Running   agent-0

4.3 Buka Worker Failover

kubectl uncordon k3d-sdv-cluster-agent-1
kubectl uncordon k3d-sdv-cluster-agent-2

4.4 Jalankan SUMO

Terminal 1:

kubectl port-forward \
  -n sdv-stf \
  service/sdv-workload \
  8000:8000

Terminal 2:

python -m src.vehicle_service.traci_reader

SUMO-GUI seharusnya berjalan.

4.5 Monitor Watchdog

Terminal 3:

kubectl logs \
  -n sdv-stf \
  deployment/watchdog \
  -f

Tunggu sampai muncul:

[REGISTERED] worker-1
[ALIVE] worker-1 ...

Jangan melakukan failure injection sebelum heartbeat benar-benar diterima oleh Watchdog.

4.6 Monitor Pod

Terminal 4:

kubectl get pods \
  -n sdv-stf \
  -o wide \
  -w

4.7 Matikan Worker 1

Terminal 5:

docker stop -t 0 \
  k3d-sdv-cluster-agent-0

Watchdog seharusnya menampilkan:

[FAILURE] worker-1 FAILED
[RECOVERY MODE] delete

[RECOVERY] Recovery requested ...
[RECOVERY] Force deleting Pod ...
[RECOVERY] Delete request sent ...

4.8 Verifikasi Replacement Workload

Monitor Pod harus menunjukkan:

Pod lama
Worker 1
Terminating

↓

Pod baru
Pending

↓

ContainerCreating
Worker 2 / Worker 3

↓

1/1 Running

Jika Pod baru berhasil 1/1 Running di Worker 2 atau Worker 3, eksperimen STF berhasil.

4.9 Tes Service

Jalankan:

kubectl port-forward \
  -n sdv-stf \
  service/sdv-workload \
  8000:8000

Tes:

curl http://localhost:8000/health

Target:

{"status":"healthy"}

4.10 Restore Worker 1

docker start \
  k3d-sdv-cluster-agent-0

Tunggu:

kubectl get nodes

hingga Worker 1 kembali Ready.

5. Eksperimen 4 — STF + Warm Standby

Tujuan

Menguji failover menggunakan standby Pod yang sudah berjalan sebelum failure.

Kondisi awal:

Worker 1
ACTIVE
1/1 Running

Worker 3
STANDBY
1/1 Running

Ketika Worker 1 gagal, Watchdog tidak membuat Pod baru.

Watchdog hanya mengalihkan Service dari Active ke Standby.

Alur:

Worker 1 gagal
↓
Heartbeat hilang
↓
Watchdog mendeteksi failure
↓
Service selector diubah
active → standby
↓
Standby yang sudah hidup mengambil alih

5.1 Bersihkan Eksperimen Sebelumnya

kubectl delete namespace sdv-stf --ignore-not-found
kubectl delete namespace sdv-warm --ignore-not-found

Pastikan Worker 1 hidup:

docker start \
  k3d-sdv-cluster-agent-0

Cek:

kubectl get nodes

5.2 Deploy Warm Standby

kubectl apply \
  -f kubernetes/warm-standby/

Cek:

kubectl get pods \
  -n sdv-warm \
  -o wide

Kondisi wajib:

watchdog      1/1 Running   server-0
heartbeat     1/1 Running   agent-0
sdv-active    1/1 Running   agent-0
sdv-standby   1/1 Running   agent-2

Bagian terpenting:

sdv-standby
1/1 Running
agent-2

Standby harus sudah hidup sebelum failure.

5.3 Cek Service Sebelum Failure

Jalankan:

kubectl get service \
  sdv-workload \
  -n sdv-warm \
  -o jsonpath='{.spec.selector}'

Target:

failover-state:active

Artinya Service masih mengarah ke Active workload pada Worker 1.

5.4 Catat Standby Pod

Jalankan:

kubectl get pods \
  -n sdv-warm \
  -l 'app=sdv-workload,failover-state=standby' \
  -o wide

Contoh:

sdv-standby-abc123
1/1 Running
agent-2

Nama Pod ini harus tetap sama setelah failover.

5.5 Jalankan SUMO

Terminal 1:

kubectl port-forward \
  -n sdv-warm \
  service/sdv-workload \
  8000:8000

Terminal 2:

python -m src.vehicle_service.traci_reader

5.6 Monitor Watchdog

Terminal 3:

kubectl logs \
  -n sdv-warm \
  deployment/watchdog \
  -f

Pastikan Watchdog menggunakan mode:

Recovery mode : warm-standby

Tunggu heartbeat:

[REGISTERED] worker-1
[ALIVE] worker-1 ...

5.7 Monitor Pod

Terminal 4:

kubectl get pods \
  -n sdv-warm \
  -o wide \
  -w

5.8 Simulasikan Failure

Terminal 5:

docker stop -t 0 \
  k3d-sdv-cluster-agent-0

Watchdog seharusnya menampilkan:

[FAILURE] worker-1 FAILED

[RECOVERY MODE] warm-standby

[WARM] Emergency failover for worker-1
[WARM] Standby ready: sdv-standby-...
[WARM] Standby node: k3d-sdv-cluster-agent-2

[WARM] Switching Service selector: active -> standby
[WARM] Service switched to standby
[WARM] Service selector verified
[WARM] Warm standby activation complete

Untuk eksperimen ini seharusnya tidak ada:

Force deleting Pod

karena mekanismenya bukan delete/recreate.

5.9 Cek Service Setelah Failure

kubectl get service \
  sdv-workload \
  -n sdv-warm \
  -o jsonpath='{.spec.selector}'

Target sesudah failure:

failover-state:standby

Artinya Service telah berpindah:

ACTIVE Worker 1
↓
STANDBY Worker 3

5.10 Pastikan Standby Pod Tidak Dibuat Ulang

Cek kembali:

kubectl get pods \
  -n sdv-warm \
  -l 'app=sdv-workload,failover-state=standby' \
  -o wide

Nama Pod harus sama dengan sebelum failure.

Contoh:

Sebelum:
sdv-standby-abc123

Sesudah:
sdv-standby-abc123

Pod tetap:

1/1 Running
agent-2

Jika Pod standby berubah menjadi:

Pending
↓
ContainerCreating
↓
Running

maka mekanisme tersebut bukan warm standby yang diharapkan.

5.11 Tes Service Setelah Takeover

Port-forward lama kemungkinan terputus setelah Active Worker gagal.

Jalankan ulang:

kubectl port-forward \
  -n sdv-warm \
  service/sdv-workload \
  8000:8000

Tes:

curl http://localhost:8000/health

Target:

{"status":"healthy"}

Jika berhasil:

Worker 1 gagal
↓
Watchdog mendeteksi
↓
Service pindah ke Standby
↓
Standby lama tetap hidup
↓
Service healthy

Eksperimen Warm Standby berhasil.

5.12 Restore Worker 1

docker start \
  k3d-sdv-cluster-agent-0

Tunggu:

kubectl get nodes

hingga Worker 1 kembali Ready.

6. Ringkasan Perbedaan Eksperimen

Eksperimen

Deteksi / Recovery

Pod Baru

Standby Sudah Hidup

K3s Vanilla

K3s default

Ya

Tidak

K3s Tuned

K3s dengan eviction/toleration lebih pendek

Ya

Tidak

STF

Heartbeat + Watchdog + force delete

Ya

Tidak

STF + Warm Standby

Heartbeat + Watchdog + service switch

Tidak

Ya

Alur ringkas:

VANILLA

Worker mati
↓
Kubernetes menunggu default timeout
↓
Pod baru

TUNED

Worker mati
↓
Kubernetes menunggu lebih singkat
↓
Pod baru

STF

Worker mati
↓
Heartbeat hilang
↓
Watchdog
↓
Force-delete Pod
↓
Pod baru

STF + WARM STANDBY

Worker mati
↓
Heartbeat hilang
↓
Watchdog
↓
Service switch
↓
Pod standby yang sudah hidup mengambil alih

7. Monitoring Tambahan

Cek seluruh node:

kubectl get nodes

Cek seluruh Pod:

kubectl get pods -A -o wide

Cek Docker container:

docker ps -a

Monitor node secara real-time:

kubectl get nodes -w

Monitor Pod secara real-time:

kubectl get pods \
  -n <namespace> \
  -o wide \
  -w

8. Membersihkan Environment Setelah Pengujian

Hapus namespace eksperimen:

kubectl delete namespace sdv-vanilla --ignore-not-found
kubectl delete namespace sdv-tuned --ignore-not-found
kubectl delete namespace sdv-stf --ignore-not-found
kubectl delete namespace sdv-warm --ignore-not-found

Pastikan Worker 1 hidup:

docker start \
  k3d-sdv-cluster-agent-0

Pastikan Worker 2 dan Worker 3 tidak cordon:

kubectl uncordon k3d-sdv-cluster-agent-1
kubectl uncordon k3d-sdv-cluster-agent-2

Cek:

kubectl get nodes

Jika seluruh pengujian sudah selesai, cluster dapat dihentikan:

k3d cluster stop sdv-cluster
