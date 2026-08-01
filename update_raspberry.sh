#!/bin/bash

# Update Raspberry Pi with latest MiLumoHomeKit program files
# This script only updates Python and shell files, preserving all configuration

set -e  # Exit on any error

# Configuration - using environment variables with defaults
RASPBERRY_USER="${RASPBERRY_USER:-pi}"
RASPBERRY_HOST="${RASPBERRY_HOST:-raspberrypi.local}"
# Note: RASPBERRY_PASSWORD should be set as an environment variable
# For security, we don't provide a default password
REMOTE_DIR="~/MiLumoHomeKit"
LOCAL_DIR="."

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Function to print colored output
print_status() {
    echo -e "${BLUE}[UPDATE]${NC} $1"
}

print_success() {
    echo -e "${GREEN}[SUCCESS]${NC} $1"
}

print_warning() {
    echo -e "${YELLOW}[WARNING]${NC} $1"
}

print_error() {
    echo -e "${RED}[ERROR]${NC} $1"
}

# Check if required environment variables are set
if [[ -z "$RASPBERRY_USER" ]] || [[ -z "$RASPBERRY_HOST" ]]; then
    print_error "RASPBERRY_USER and RASPBERRY_HOST environment variables must be set"
    exit 1
fi

# Check if sshpass is available
if ! command -v sshpass &> /dev/null; then
    print_error "sshpass is required but not installed. Install with: brew install hudochenkov/sshpass/sshpass"
    exit 1
fi

print_status "Starting Raspberry Pi update process..."
print_warning "This will update ONLY program files (.py and .sh), preserving all configuration"
print_warning "Make sure to set RASPBERRY_USER, RASPBERRY_HOST, and RASPBERRY_PASSWORD environment variables"

# Create list of files to update (Python and shell files only)
FILES_TO_UPDATE=(
    "main.py"
    "alexa_smarthome.py"
    "alexa_event_gateway.py"
    "alexa_accessory.py"
    "alexa_device_manager.py"
    "alexa_tts_manager.py"
    "notification_manager.py"
    "config_manager.py"
    "combined_bridge.py"
    "hue_client.py"
    "hue_light_accessory.py"
    "hue_bridge_accessory.py"
    "mp3_player.py"
    "device_drivers.py"
    "oauth_server.py"
    "rest_api_server.py"
    "audit_log.py"
    "tuya_client.py"
    "tuya_event_monitor.py"
    "tuya_pulsar.py"
    "pyproject.toml"
    "audioConf.sh"
    "audioConf_improved.sh"
    "audioTest.sh"
    "backup_configs.sh"
    "deploy_to_pi.sh"
    "installDaemon.sh"
    "status.sh"
    "test_command_execution.py"
    "test_rest_api.py"
    "test_url_commands.py"
    "update_raspberry.sh"
    "create_token.sh"
    "send_to_raspberry.sh"
)

# Verify local files exist
print_status "Verifying local files exist..."
missing_files=()
for file in "${FILES_TO_UPDATE[@]}"; do
    if [[ ! -f "$LOCAL_DIR/$file" ]]; then
        missing_files+=("$file")
    fi
done

if [[ ${#missing_files[@]} -gt 0 ]]; then
    print_error "Missing local files:"
    printf '  %s\n' "${missing_files[@]}"
    exit 1
fi

print_success "All local files verified"

# Check if password is set
if [[ -z "$RASPBERRY_PASSWORD" ]]; then
    print_warning "RASPBERRY_PASSWORD environment variable not set"
    read -s -p "Enter password for $RASPBERRY_USER@$RASPBERRY_HOST: " RASPBERRY_PASSWORD
    echo
fi

# Check connection to Raspberry Pi
print_status "Testing connection to Raspberry Pi..."
if ! sshpass -p "$RASPBERRY_PASSWORD" ssh -o ConnectTimeout=10 -o BatchMode=no "$RASPBERRY_USER@$RASPBERRY_HOST" "echo 'Connection test successful'" &>/dev/null; then
    print_error "Cannot connect to Raspberry Pi at $RASPBERRY_USER@$RASPBERRY_HOST"
    print_error "Please check:"
    print_error "  - Network connectivity"
    print_error "  - Raspberry Pi is powered on"
    print_error "  - SSH credentials are correct"
    exit 1
fi

print_success "Connected to Raspberry Pi successfully"

# First, run the configuration/media backup script on the Raspberry Pi (if present)
print_status "Running remote configuration/media backup using backup_configs.sh (if available)..."

# Copy backup script to remote and run it to ensure configs and media (mp3s) are saved
if sshpass -p "$RASPBERRY_PASSWORD" scp ./backup_configs.sh "$RASPBERRY_USER@$RASPBERRY_HOST:$REMOTE_DIR/"; then
    print_status "backup_configs.sh copied to remote"
    if sshpass -p "$RASPBERRY_PASSWORD" ssh "$RASPBERRY_USER@$RASPBERRY_HOST" "cd $REMOTE_DIR && chmod +x backup_configs.sh && ./backup_configs.sh"; then
        print_success "Remote configuration/media backup completed"
    else
        print_warning "Remote backup script ran but returned a non-zero exit code or produced warnings"
    fi
else
    print_warning "Could not copy backup_configs.sh to remote. Falling back to file-level backup only."
fi

# Create backup of current program files on Raspberry Pi (existing behavior)
print_status "Creating backup of current program files on Raspberry Pi..."
timestamp=$(date +%Y%m%d_%H%M%S)
backup_cmd="mkdir -p $REMOTE_DIR/backups/backup_$timestamp && "

for file in "${FILES_TO_UPDATE[@]}"; do
    backup_cmd+="if [[ -f $REMOTE_DIR/$file ]]; then cp $REMOTE_DIR/$file $REMOTE_DIR/backups/backup_$timestamp/; fi && "
done

backup_cmd+="echo 'Backup completed'"

if ! sshpass -p "$RASPBERRY_PASSWORD" ssh "$RASPBERRY_USER@$RASPBERRY_HOST" "$backup_cmd"; then
    print_error "Failed to create backup on Raspberry Pi"
    exit 1
fi

print_success "Backup created at $REMOTE_DIR/backups/backup_$timestamp"

print_status "Ensuring required system packages are installed on Raspberry Pi (ffmpeg, alsa-utils, mpv, pulseaudio)"
install_packages_cmd="sudo apt update -y && sudo apt install -y ffmpeg alsa-utils mpv pulseaudio pulseaudio-utils || true"
if sshpass -p "$RASPBERRY_PASSWORD" ssh "$RASPBERRY_USER@$RASPBERRY_HOST" "$install_packages_cmd"; then
    print_success "Required system packages ensured on Raspberry Pi"
else
    print_warning "Could not ensure system packages on Raspberry Pi (you may need to run apt manually)"
fi

# Stop the service before updating
print_status "Stopping MiLumoHomeKit service..."
stop_cmd="sudo systemctl stop milumohomekit || echo 'Service was not running'"
sshpass -p "$RASPBERRY_PASSWORD" ssh "$RASPBERRY_USER@$RASPBERRY_HOST" "$stop_cmd"

print_success "Service stopped"

# Update files
print_status "Updating program files..."
update_count=0
failed_updates=()

for file in "${FILES_TO_UPDATE[@]}"; do
    print_status "Updating $file..."
    
    if sshpass -p "$RASPBERRY_PASSWORD" scp "$LOCAL_DIR/$file" "$RASPBERRY_USER@$RASPBERRY_HOST:$REMOTE_DIR/$file"; then
        print_success "Updated $file"
        ((update_count++))
    else
        print_error "Failed to update $file"
        failed_updates+=("$file")
    fi
done

# Update permissions for shell scripts
print_status "Setting executable permissions for shell scripts..."
chmod_cmd="cd $REMOTE_DIR && "
chmod_cmd+="chmod +x *.sh 2>/dev/null || true && "
chmod_cmd+="echo 'Permissions updated'"

sshpass -p "$RASPBERRY_PASSWORD" ssh "$RASPBERRY_USER@$RASPBERRY_HOST" "$chmod_cmd"

# Optional: sync Tampermonkey userscripts to Pi (same tunnel, /tm/<token>/ routes)
if [[ -x "./sync_userscripts_to_pi.sh" ]]; then
    echo
    read -p "Also sync Tampermonkey userscripts to the Pi? (y/N): " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        print_status "Syncing userscripts..."
        if ./sync_userscripts_to_pi.sh; then
            print_success "Userscripts synced"
        else
            print_warning "Userscript sync failed (API code was still updated)"
        fi
    fi
fi

# Display update summary
echo
print_status "Update Summary:"
echo "  Files updated successfully: $update_count"
echo "  Files failed to update: ${#failed_updates[@]}"

if [[ ${#failed_updates[@]} -gt 0 ]]; then
    print_warning "Failed to update these files:"
    printf '    %s\n' "${failed_updates[@]}"
fi

# Ask user if they want to restart the service
echo
read -p "Do you want to restart the MiLumoHomeKit service now? (y/N): " -n 1 -r
echo
if [[ $REPLY =~ ^[Yy]$ ]]; then
    print_status "Restarting MiLumoHomeKit service..."
    restart_cmd="sudo systemctl start milumohomekit && sleep 2 && sudo systemctl status milumohomekit --no-pager"
    
    if sshpass -p "$RASPBERRY_PASSWORD" ssh "$RASPBERRY_USER@$RASPBERRY_HOST" "$restart_cmd"; then
        print_success "Service restarted successfully"
    else
        print_error "Failed to restart service"
        print_warning "You can restart manually with: sudo systemctl start milumohomekit"
    fi
else
    print_warning "Service not restarted. Start manually when ready with: sudo systemctl start milumohomekit"
fi

# Show final status
echo
print_success "Raspberry Pi update completed!"
print_status "Configuration files were preserved and not modified"
print_status "Backup available at: $REMOTE_DIR/backups/backup_$timestamp"

if [[ ${#failed_updates[@]} -eq 0 ]]; then
    print_success "All files updated successfully"
else
    print_warning "Some files failed to update - check the summary above"
    exit 1
fi
