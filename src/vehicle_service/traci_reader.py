import os
import time

import requests
import traci


EGO_VEHICLE_ID = "ego_vehicle"

VEHICLE_SERVICE_URL = (
    "http://localhost:8000/vehicle-state"
)

REAL_TIME_STEP = 0.033333


def send_vehicle_state(data):

    try:

        response = requests.post(
            VEHICLE_SERVICE_URL,
            json=data,
            timeout=1
        )

        response.raise_for_status()

        processed = response.json()

        state = processed["data"]

        if (
            int(
                data["simulation_time"]
            ) !=
            int(
                data["simulation_time"]
                - 0.033333
            )
        ):

            print(
                f"[VEHICLE] "
                f"time="
                f"{data['simulation_time']:.2f}s "
                f"| speed="
                f"{state['speed_kmh']:.2f} km/h "
                f"| lane="
                f"{state['lane']} "
                f"| state="
                f"{state['motion_state']}"
            )

        return state

    except requests.RequestException as error:

        print(
            "Vehicle service unavailable: "
            f"{error}"
        )

        return None


def main():

    project_root = os.path.abspath(
        os.path.join(
            os.path.dirname(__file__),
            "..",
            ".."
        )
    )

    sumo_config = os.path.join(
        project_root,
        "sumo",
        "simulation.sumocfg"
    )

    sumo_command = [
        "sumo-gui",
        "-c",
        sumo_config,
        "--start"
    ]

    print(
        "Starting SUMO-GUI..."
    )

    traci.start(
        sumo_command
    )

    try:

        while (
            traci.simulation
            .getMinExpectedNumber()
            > 0
        ):

            traci.simulationStep()

            simulation_time = (
                traci.simulation
                .getTime()
            )

            vehicles = (
                traci.vehicle
                .getIDList()
            )

            if (
                EGO_VEHICLE_ID
                in vehicles
            ):

                speed = (
                    traci.vehicle.getSpeed(
                        EGO_VEHICLE_ID
                    )
                )

                lane = (
                    traci.vehicle.getLaneID(
                        EGO_VEHICLE_ID
                    )
                )

                lane_position = (
                    traci.vehicle
                    .getLanePosition(
                        EGO_VEHICLE_ID
                    )
                )

                x, y = (
                    traci.vehicle
                    .getPosition(
                        EGO_VEHICLE_ID
                    )
                )

                vehicle_data = {
                    "vehicle_id":
                        EGO_VEHICLE_ID,

                    "simulation_time":
                        simulation_time,

                    "speed":
                        speed,

                    "lane":
                        lane,

                    "lane_position":
                        lane_position,

                    "x":
                        x,

                    "y":
                        y
                }

                send_vehicle_state(
                    vehicle_data
                )

            time.sleep(
                REAL_TIME_STEP
            )

    finally:

        traci.close()

        print(
            "Simulation finished."
        )


if __name__ == "__main__":
    main()
