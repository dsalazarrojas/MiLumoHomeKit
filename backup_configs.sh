#!/bin/bash

# MiLumoHomeKit Configuration Backup Script
# This script backs up existing configurations before deployment

set -e

BACKUP_DIR="$HOME/milumohomekit_backup_$(date +%Y%m%d_%H%M%S)"
CONFIG_FILES=(
    "$HOME/MiLumoHomeKit/config/devices.json"
    "$HOME/MiLumoHomeKit/config/hue_bridge.json"
    "$HOME/MiLumoHomeKit/config/homekit_state.json"
    "$HOME/.homebridge/config.json"
    "$HOME/.homebridge/persist"
    "$HOME/MiLumoHomeKit/media/mp3s"
)

echo "Creating backup directory: $BACKUP_DIR"
mkdir -p "$BACKUP_DIR"

echo "Backing up configuration files..."

for config_path in "${CONFIG_FILES[@]}"; do
    if [ -e "$config_path" ]; then
        echo "  Backing up: $config_path"
        # Create directory structure in backup
        backup_path="$BACKUP_DIR$(dirname "$config_path")"
        mkdir -p "$backup_path"
        cp -r "$config_path" "$backup_path/"
    else
        echo "  Skipping (not found): $config_path"
    fi
done

# Backup systemd service files
echo "Backing up systemd services..."
SYSTEMD_SERVICES=(
    "/etc/systemd/system/milumohomekit.service"
    "/etc/systemd/system/homebridge.service"
)

for service in "${SYSTEMD_SERVICES[@]}"; do
    if [ -e "$service" ]; then
        echo "  Backing up: $service"
        mkdir -p "$BACKUP_DIR/etc/systemd/system"
        sudo cp "$service" "$BACKUP_DIR/etc/systemd/system/"
    fi
done

# Create restore script
cat > "$BACKUP_DIR/restore.sh" << 'EOF'
#!/bin/bash
# Restore script generated during backup

set -e

BACKUP_DIR="$(dirname "$0")"
echo "Restoring from backup: $BACKUP_DIR"

# Stop services
sudo systemctl stop milumohomekit || true
sudo systemctl stop homebridge || true

# Restore configuration files
if [ -d "$BACKUP_DIR$HOME/MiLumoHomeKit/config" ]; then
    echo "Restoring MiLumoHomeKit config..."
    mkdir -p $HOME/MiLumoHomeKit/config
    cp -r "$BACKUP_DIR$HOME/MiLumoHomeKit/config/"* $HOME/MiLumoHomeKit/config/
fi

if [ -d "$BACKUP_DIR$HOME/MiLumoHomeKit/media" ]; then
    echo "Restoring media files..."
    mkdir -p $HOME/MiLumoHomeKit/media
    cp -r "$BACKUP_DIR$HOME/MiLumoHomeKit/media/"* $HOME/MiLumoHomeKit/media/
fi

if [ -d "$BACKUP_DIR$HOME/.homebridge" ]; then
    echo "Restoring Homebridge config..."
    mkdir -p $HOME/.homebridge
    cp -r "$BACKUP_DIR$HOME/.homebridge/"* $HOME/.homebridge/
fi

# Restore systemd services
if [ -d "$BACKUP_DIR/etc/systemd/system" ]; then
    echo "Restoring systemd services..."
    sudo cp "$BACKUP_DIR/etc/systemd/system/"* /etc/systemd/system/
    sudo systemctl daemon-reload
fi

echo "Restore completed. You may need to start services manually:"
echo "  sudo systemctl start milumohomekit"
echo "  sudo systemctl start homebridge"
EOF

chmod +x "$BACKUP_DIR/restore.sh"

echo ""
echo "Backup completed successfully!"
echo "Backup location: $BACKUP_DIR"
echo "To restore configurations later, run: $BACKUP_DIR/restore.sh"
echo ""
