#!/bin/bash

echo "============================================================"
echo "           MiLumoHomeKit Status Check"
echo "============================================================"
echo

# Check if service is running
echo "🔍 Service Status:"
echo "-------------------"
sudo systemctl status milumohomekit --no-pager -l
echo

# Check running processes
echo "🔧 Running Processes:"
echo "---------------------"
ps aux | grep -E "(uv|main.py)" | grep -v grep | grep -v status.sh
echo

# Check network binding
echo "🌐 Network Status:"
echo "------------------"
ss -ltnp 2>/dev/null | grep -E ':8081|:51826' || echo "API port 8081 and HomeKit port 51826 not found"
echo

# Show recent logs (last 10 lines)
echo "📋 Recent Logs (last 10 lines):"
echo "--------------------------------"
journalctl -u milumohomekit --no-pager -n 10
echo

# Check config files
echo "📁 Configuration Files:"
echo "-----------------------"
if [ -f "config/hue_config.json" ]; then
    echo "✅ Hue configuration found"
else
    echo "❌ Hue configuration missing"
fi

if [ -f "config/hap_config.json" ]; then
    echo "✅ HomeKit configuration found"
else
    echo "❌ HomeKit configuration missing"
fi
echo

# Quick service control options
echo "🎛️  Service Control Commands:"
echo "-----------------------------"
echo "Start:   sudo systemctl start milumohomekit"
echo "Stop:    sudo systemctl stop milumohomekit"
echo "Restart: sudo systemctl restart milumohomekit"
echo "Logs:    journalctl -u milumohomekit -f"
echo

echo "============================================================"
