import json
import socket
import time


HOST = "0.0.0.0"
PORT = 9999


sock = socket.socket(
    socket.AF_INET,
    socket.SOCK_DGRAM
)

sock.bind(
    (HOST, PORT)
)

print(
    f"Listening for heartbeat "
    f"on UDP {HOST}:{PORT}"
)

count = 0
start_time = time.time()


while True:

    data, address = sock.recvfrom(
        4096
    )

    heartbeat = json.loads(
        data.decode("utf-8")
    )

    count += 1

    # Print setiap 30 heartbeat
    if count % 30 == 0:

        elapsed = (
            time.time() - start_time
        )

        rate = (
            count / elapsed
            if elapsed > 0
            else 0
        )

        print(
            f"Heartbeat received | "
            f"worker="
            f"{heartbeat['worker_id']} | "
            f"seq="
            f"{heartbeat['sequence']} | "
            f"sim_time="
            f"{heartbeat['simulation_time']:.2f}s | "
            f"rate≈{rate:.2f} Hz"
        )
