#!/usr/bin/env bash
set -euo pipefail

# ====== config ======
VENV_DIR="${VENV_DIR:-/home/${SUDO_USER:-$USER}/tugasakhir/venv}"
INSTALL_NETWORK_TOOLS="${INSTALL_NETWORK_TOOLS:-1}"   # 1=yes, 0=no
INSTALL_BUILD_DEPS="${INSTALL_BUILD_DEPS:-1}"         # 1=yes, 0=no (for compiling some python wheels if needed)
MAKE_PYTHON_DEFAULT="${MAKE_PYTHON_DEFAULT:-1}"       # 1=install python-is-python3 so "python" works
MAKE_PIP_DEFAULT="${MAKE_PIP_DEFAULT:-1}"             # 1=make "pip" point to pip3
PIP_PACKAGES="${PIP_PACKAGES:-psutil requests}"

# ====== helpers ======
need_sudo() {
  if [ "${EUID:-$(id -u)}" -ne 0 ]; then
    echo "Please run with sudo: sudo $0"
    exit 1
  fi
}

have() { command -v "$1" >/dev/null 2>&1; }

log() { echo -e "\n==> $*"; }

# ====== main ======
need_sudo

log "Updating apt index..."
apt-get update -y

log "Installing Python runtime (python3, pip3, venv)..."
apt-get install -y python3 python3-pip python3-venv python3-setuptools python3-wheel

if [ "$MAKE_PYTHON_DEFAULT" = "1" ]; then
  log "Making 'python' command point to python3 (python-is-python3)..."
  apt-get install -y python-is-python3 || true
fi

if [ "$INSTALL_BUILD_DEPS" = "1" ]; then
  log "Installing build dependencies (useful for some pip packages)..."
  apt-get install -y build-essential python3-dev pkg-config libffi-dev libssl-dev
fi

if [ "$INSTALL_NETWORK_TOOLS" = "1" ]; then
  log "Installing network tools (iw, iproute2, ethtool, ping, curl, dnsutils)..."
  apt-get install -y iw iproute2 ethtool iputils-ping curl dnsutils
  # nmcli optional: only if you use NetworkManager
  apt-get install -y network-manager || true
fi

# Create venv as the calling user (not root)
CALLER="${SUDO_USER:-$USER}"
CALLER_HOME="$(eval echo "~${CALLER}")"

log "Creating virtual environment at: ${VENV_DIR}"
mkdir -p "$(dirname "$VENV_DIR")"
chown -R "$CALLER":"$CALLER" "$(dirname "$VENV_DIR")"

sudo -u "$CALLER" python3 -m venv "$VENV_DIR"

log "Upgrading pip inside venv..."
sudo -u "$CALLER" bash -lc "source '$VENV_DIR/bin/activate' && python -m pip install --upgrade pip"

if [ -n "$PIP_PACKAGES" ]; then
  log "Installing pip packages into venv: $PIP_PACKAGES"
  sudo -u "$CALLER" bash -lc "source '$VENV_DIR/bin/activate' && pip install --upgrade $PIP_PACKAGES"
fi

if [ "$MAKE_PIP_DEFAULT" = "1" ]; then
  # Create a symlink so "pip" works (optional). Safer to do only if pip doesn't exist.
  if ! have pip && have pip3; then
    log "Creating /usr/local/bin/pip -> pip3 (so 'pip' works)..."
    ln -sf "$(command -v pip3)" /usr/local/bin/pip
  fi
fi

log "Done."
echo "Next steps (run as normal user):"
echo "  source '$VENV_DIR/bin/activate'"
echo "  python --version"
echo "  pip --version"