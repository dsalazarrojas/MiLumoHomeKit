# Security Policy

## Supported Versions

| Version | Supported          |
| ------- | ------------------ |
| 1.0.x   | :white_check_mark: |

## Reporting a Vulnerability

If you discover a security vulnerability in this project, please report it by creating a private security advisory on GitHub or by emailing the maintainers.

**Please do not report security vulnerabilities through public GitHub issues.**

## Security Considerations

### Network Security
- This bridge runs on your local network and exposes a HomeKit server
- Ensure your network is properly secured with WPA3/WPA2
- Consider running on an isolated IoT VLAN if possible

### Configuration Security
- **NEVER** commit configuration files to version control
- Configuration files contain Hue Bridge authentication credentials
- HomeKit pairing data should be kept private

### Authentication
- Hue Bridge authentication uses secure API keys
- HomeKit uses encrypted communication
- No user passwords are stored by this application

### Data Privacy
- This bridge only accesses light on/off states
- No personal data is collected or transmitted
- All communication stays within your local network

## Protected Information

The following files contain sensitive information and are excluded from version control:
- `config/hue_config.json` - Hue Bridge authentication
- `config/hap_config.json` - HomeKit pairing data
- `*.log` files - May contain IP addresses and device names

## Best Practices

1. Run the bridge on a dedicated device (Raspberry Pi)
2. Keep the system updated
3. Use strong WiFi security
4. Monitor access logs if running in production
5. Restart the bridge periodically for stability