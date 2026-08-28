from datetime import datetime, timezone
from typing import Optional

from fastapi import FastAPI
from pydantic import BaseModel


app = FastAPI(
    title="SDV Vehicle Service",
    version="1.0.0"
)


class VehicleState(BaseModel):
    vehicle_id: str
    simulation_time: float
    speed: float
    lane: str
    lane_position: float
    x: float
    y: float


latest_state: Optional[dict] = None


def process_vehicle_state(state: VehicleState) -> dict:
    """
    Simple SDV workload.

    Converts raw SUMO vehicle information into an interpreted
    vehicle operating state.
    """

    speed_kmh = state.speed * 3.6

    if state.speed < 0.1:
        motion_state = "STOPPED"
    elif speed_kmh < 30:
        motion_state = "LOW_SPEED"
    elif speed_kmh < 60:
        motion_state = "NORMAL"
    else:
        motion_state = "HIGH_SPEED"

    return {
        "vehicle_id": state.vehicle_id,
        "simulation_time": state.simulation_time,

        "speed_mps": round(state.speed, 2),
        "speed_kmh": round(speed_kmh, 2),

        "lane": state.lane,
        "lane_position": round(state.lane_position, 2),

        "coordinates": {
            "x": round(state.x, 2),
            "y": round(state.y, 2)
        },

        "motion_state": motion_state,

        "processed_at": datetime.now(timezone.utc).isoformat()
    }


@app.get("/")
def root():
    return {
        "service": "SDV Vehicle Service",
        "status": "running"
    }


@app.get("/health")
def health():
    return {
        "status": "healthy"
    }


@app.post("/vehicle-state")
def receive_vehicle_state(state: VehicleState):
    global latest_state

    latest_state = process_vehicle_state(state)

    return {
        "status": "processed",
        "data": latest_state
    }


@app.get("/vehicle-state")
def get_vehicle_state():
    if latest_state is None:
        return {
            "status": "waiting",
            "message": "No vehicle data received yet"
        }

    return latest_state
