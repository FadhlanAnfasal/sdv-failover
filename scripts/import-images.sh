#!/usr/bin/env bash

set -e

CLUSTER_NAME="sdv-cluster"

echo "Importing Docker images into k3d..."

k3d image import \
    sdv-workload:local \
    -c "$CLUSTER_NAME"

k3d image import \
    heartbeat:local \
    -c "$CLUSTER_NAME"

k3d image import \
    watchdog:local \
    -c "$CLUSTER_NAME"

echo "Images imported successfully."
