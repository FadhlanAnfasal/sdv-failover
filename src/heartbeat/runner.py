import os
import time

import requests

from src.heartbeat.publisher import HeartbeatPublisher


VEHICLE_SERVICE_URL = os.getenv(
    "VEHICLE_SERVICE_URL",
    "http://sdv-workload:8000/vehicle-state"
)

HEARTBEAT_INTERVAL = float(
    os.getenv(
        "HEARTBEAT_INTERVAL",
        "0.033333"
    )
)


def main():
    publisher = HeartbeatPublisher()

    session = requests.Session()

    last_simulation_time = None

    print(
        "Heartbeat service started"
    )

    print(
        f"Worker ID: "
        f"{publisher.worker_id}"
    )

    print(
        f"Vehicle Service: "
        f"{VEHICLE_SERVICE_URL}"
    )

    print(
        f"Watchdog: "
        f"{publisher.watchdog_host}:"
        f"{publisher.watchdog_port}"
    )

    print(
        f"Target interval: "
        f"{HEARTBEAT_INTERVAL} s"
    )

    next_tick = time.monotonic()

    try:

        while True:

            try:

                response = session.get(
                    VEHICLE_SERVICE_URL,
                    timeout=0.2
                )

                if response.ok:

                    state = response.json()

                    simulation_time = (
                        state.get(
                            "simulation_time"
                        )
                    )

                    vehicle_id = state.get(
                        "vehicle_id",
                        "ego_vehicle"
                    )

                    # Hanya kirim heartbeat
                    # jika data SUMO berubah.
                    if (
                        simulation_time
                        is not None
                        and
                        simulation_time
                        != last_simulation_time
                    ):

                        heartbeat = (
                            publisher.publish(
                                simulation_time,
                                vehicle_id
                            )
                        )

                        last_simulation_time = (
                            simulation_time
                        )

                        if (
                            heartbeat[
                                "sequence"
                            ] % 30 == 0
                        ):

                            print(
                                "[HEARTBEAT] "
                                f"worker="
                                f"{heartbeat['worker_id']} "
                                f"| seq="
                                f"{heartbeat['sequence']} "
                                f"| sim_time="
                                f"{simulation_time:.2f}s"
                            )

            except requests.RequestException:

                # Vehicle service belum tersedia /
                # sedang gagal.
                pass

            next_tick += HEARTBEAT_INTERVAL

            sleep_time = (
                next_tick
                - time.monotonic()
            )

            if sleep_time > 0:

                time.sleep(
                    sleep_time
                )

            else:

                # Kalau loop terlambat,
                # reset scheduler.
                next_tick = (
                    time.monotonic()
                )

    except KeyboardInterrupt:

        print(
            "Heartbeat service stopped."
        )

    finally:

        publisher.close()


if __name__ == "__main__":
    main()
