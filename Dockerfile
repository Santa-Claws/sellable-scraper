# ─────────────────────────────────────────────────────────────────────────────
# sellable-scraper Dockerfile
#
# What this does:
#   1. Starts from an official slim Python 3.12 image (small, secure base)
#   2. Installs our Python dependencies from requirements.txt
#   3. Copies the source code into the container
#   4. Runs main.py, which starts the scheduler loop
#
# The container runs indefinitely — the scheduler inside main.py wakes up
# every RUN_INTERVAL_HOURS and scrapes Printables, then goes back to sleep.
# ─────────────────────────────────────────────────────────────────────────────

# Use Python 3.12 slim — "slim" means no extra OS packages pre-installed,
# which keeps the image size small and the attack surface minimal.
FROM python:3.12-slim

# Set the working directory inside the container.
# All subsequent COPY and RUN commands are relative to /app.
WORKDIR /app

# Copy dependency list first (before source code).
# Docker caches each layer — by copying requirements.txt first, the
# dependency install layer is only rebuilt when requirements change,
# not every time we change a .py file. This speeds up rebuilds a lot.
COPY requirements.txt .

# Install Python dependencies.
# --no-cache-dir: don't store the pip download cache in the image (saves space)
# --upgrade pip: make sure pip itself is current before installing
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Copy the source code into the container.
# We copy src/ separately so the layer cache isn't busted by data/ or tests/.
COPY src/ ./src/

# Create the data directory where SQLite will write the dedup database.
# This gets overridden by the docker-compose volume mount, but having it
# here means the container works even without the volume.
RUN mkdir -p /app/data

# Run the main scheduler script.
# Using `python -u` (unbuffered) so log output appears immediately in
# `docker-compose logs` instead of being held in a buffer.
CMD ["python", "-u", "src/main.py"]
