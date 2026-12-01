#!/bin/bash
# AlwaysBot - Installation script for Ubuntu
# Run as: bash install.sh

set -e

echo "=== AlwaysBot Installation ==="

# Update system
sudo apt update && sudo apt upgrade -y

# Install essentials
sudo apt install -y curl git ca-certificates gnupg lsb-release

# Docker
echo "Installing Docker..."
curl -fsSL https://get.docker.com -o get-docker.sh
sudo sh get-docker.sh
sudo usermod -aG docker $USER
rm get-docker.sh

# Docker Compose
sudo apt install -y docker-compose-plugin

# Tailscale
echo "Installing Tailscale..."
curl -fsSL https://tailscale.com/install.sh | sh

echo ""
echo "=== Installation de base terminée ==="
echo "Prochaines étapes :"
echo "1. Reconnecte-toi (pour le groupe docker)"
echo "2. Lance : sudo tailscale up"
echo "3. Clone le repo : git clone https://github.com/annaoptimus/alwaysbot.git"
echo "4. Suis les instructions dans docs/setup.md"
