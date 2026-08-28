import json
import os
import socket
import time


class HeartbeatPublisher:
    def __init__(self):
        self.worker_id = os.getenv(
            "WORKER_ID",
            "worker-1"
        )

        self.watchdog_host = os.getenv(
            "WATCHDOG_HOST",
            "127.0.0.1"
        )

        self.watchdog_port = int(
            os.getenv(
                "WATCHDOG_PORT",
                "9999"
            )
        )

        self.sequence = 0

        self.socket = socket.socket(
            socket.AF_INET,
            socket.SOCK_DGRAM
        )

    def publish(
        self,
        simulation_time,
        vehicle_id
    ):
        self.sequence += 1

        heartbeat = {
            "worker_id": self.worker_id,
            "vehicle_id": vehicle_id,
            "sequence": self.sequence,
            "simulation_time": round(
                simulation_time,
                6
            ),
            "sent_at_ns": time.time_ns(),
            "status": "ALIVE"
        }

        message = json.dumps(
            heartbeat
        ).encode("utf-8")

        self.socket.sendto(
            message,
            (
                self.watchdog_host,
                self.watchdog_port
            )
        )

        return heartbeat

    def close(self):
        self.socket.close()
