# quiet_smart Architecture

## Overview
A Python application for monitoring SMART data from SSDs/NVMe drives with notifications and automated reporting.

## Components

### Main Script: `quiet_smart.py`
**Responsibilities:**
- Argument parsing (`-c/--cron`, `-d/--delete`, `--test`)
- Cronjob management for current user
- SMART data collection and parsing
- State comparison and change detection
- Report generation
- Persistent notification system
- Test mode simulation

### Dependencies and Tools
- `smartctl` (smartmontools package) - SMART data collection
- `python-crontab` - Cron job management
- `notify-send` - Linux desktop notifications
- Standard Python libraries: `json`, `argparse`, `subprocess`, `datetime`

### Data Storage
- `state.json` - Previous run metrics for comparison
- `report_YYYYMMDD_HHMM.txt` - Human-readable reports
- `backup/` - Code backups with ISO timestamps

### No Database Required
Simple file-based storage for state and reports.

## API/Endpoints (Script Entry Points)

### Command Line Interface
```bash
python quiet_smart.py -c           # Install daily cron job
python quiet_smart.py -d           # Delete cron job
python quiet_smart.py --test       # Test mode (simulate changes)
python quiet_smart.py              # Normal monitoring run
```

### Cron Job Entry
```cron
0 9 * * * /usr/bin/python3 /ARCHIVE/Programming/quiet_smart/quiet_smart.py >> /ARCHIVE/Programming/quiet_smart/cron.log 2>&1
```

## Business Logic Rules

### Warning Thresholds (Triggers Notifications)
- **Reallocated Sectors**: Any increase from previous value
- **Media/Data Integrity Errors**: Any increase from previous value  
- **Critical Warning**: Any non-zero value
- **Available Spare %**: Any decrease below 95%
- **Warning/Critical Temperature Time**: Any increase from previous value
- **Unsafe Shutdowns**: Any increase from previous value

### Notification Behavior
- Persistent notifications (expire-time=0)
- Remain until user dismisses
- Include old/new values and percentage change

### Test Mode Rules
- Override previous metrics to -1
- Force all metrics to appear changed
- Calculate percentage changes from -1 baseline
- Display console output without modifying state.json

## Known Constraints
- Linux environment required
- Current user cron jobs only
- Requires sudo access for smartctl commands
- Desktop environment needed for notifications

## Current Feature Status
- ✅ SMART data collection (JSON + text parsing)
- ✅ State persistence (JSON file)  
- ✅ Change detection (percentage calculations)
- ✅ Report generation (timestamped files)
- ✅ Notification system (persistent desktop alerts)
- ✅ Cron management (install/remove daily jobs)
- ✅ Test mode (simulated -1 baseline)
- ✅ USB drive filtering (excludes USB/Cruzer drives)
- ✅ Multi-format support (SATA SSD + NVMe)

## Known Issues/Constraints
- Requires sudo for smartctl (may need sudoers configuration)
- Desktop session required for notifications
- Limited to drives detected by smartctl
