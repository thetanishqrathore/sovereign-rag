#!/bin/bash
set -e  # Exit immediately if a command exits with a non-zero status.

# 1. Tear down existing containers
echo ">>> [iter] Stopping services..."
./run.sh down

# 2. Pull latest code from git
echo ">>> [iter] Pulling latest changes..."
git pull

# 3. Rebuild and restart the stack
echo ">>> [iter] Rebuilding and restarting..."
./run.sh restart --rebuild

# 4. Tail logs (this will block until Ctrl+C)
echo ">>> [iter] Following logs..."
./run.sh logs
