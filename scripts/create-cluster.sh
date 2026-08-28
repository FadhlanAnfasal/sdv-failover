#!/usr/bin/env bash

set -e

CLUSTER_NAME="sdv-cluster"

if k3d cluster list | awk 'NR > 1 {print $1}' | grep -qx "$CLUSTER_NAME"; then
    echo "Cluster $CLUSTER_NAME already exists."
else
    echo "Creating K3s cluster..."

    k3d cluster create "$CLUSTER_NAME" \
        --servers 1 \
        --agents 3
fi

echo "Applying node labels..."

kubectl label node \
    k3d-sdv-cluster-server-0 \
    sdv-role=master \
    --overwrite

kubectl label node \
    k3d-sdv-cluster-agent-0 \
    sdv-role=worker-1 \
    failover-role=active-primary \
    --overwrite

kubectl label node \
    k3d-sdv-cluster-agent-1 \
    sdv-role=worker-2 \
    failover-role=active-secondary \
    --overwrite

kubectl label node \
    k3d-sdv-cluster-agent-2 \
    sdv-role=worker-3 \
    failover-role=backup \
    --overwrite

echo
echo "Cluster ready:"
kubectl get nodes
