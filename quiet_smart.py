#!/usr/bin/env python3
"""
quiet_smart - SMART Drive Monitoring with Notifications
Monitors SSD/NVMe drives for health changes and sends persistent notifications.
"""

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
import re
import random

try:
    from crontab import CronTab
except ImportError:
    print( "Error: python-crontab not installed. Run: pip install python-crontab" );
    sys.exit( 1 );

REPORT_DIR = Path.home() / "quiet_smart_reports";
SCRIPT_DIR = Path( __file__ ).parent.absolute();
STATE_FILE = SCRIPT_DIR / "state.json";
CRON_COMMENT = "quiet_smart_monitor";

class SMARTMonitor:
    def __init__( self, test_mode=False ):
        self.test_mode = test_mode;
        self.warnings = [];
        
    def get_drives( self ):
        """Get list of non-USB drives"""
        try:
            result = subprocess.run( 
                ["lsblk", "-d", "-o", "NAME,SIZE,TYPE,MODEL,TRAN"], 
                capture_output=True, text=True, check=True 
            );
            drives = [];
            for line in result.stdout.strip().split( '\n' )[1:]:  # Skip header
                parts = line.split();
                if len( parts ) >= 1 and re.search( r'(nvme|sd)', parts[0] ):
                    # Skip if transport is USB or if model contains USB/Cruzer
                    line_lower = line.lower();
                    if 'usb' not in line_lower and 'cruzer' not in line_lower:
                        drives.append( parts[0] );
            return drives;
        except subprocess.CalledProcessError as e:
            print( f"Error getting drives: {e}" );
            return [];

    def get_smart_data( self, drive ):
        """Get SMART data for a drive"""
        try:
            # Try JSON format first
            result = subprocess.run( 
                ["sudo", "smartctl", "-a", "--json", f"/dev/{drive}"], 
                capture_output=True, text=True, check=True 
            );
            
            try:
                data = json.loads( result.stdout );
                return self.parse_smart_json( data, drive );
            except json.JSONDecodeError:
                # Fallback to text parsing
                return self.parse_smart_text( result.stdout, drive );
                
        except subprocess.CalledProcessError as e:
            # NVMe devices may return exit code 4 if the self-test log is unsupported,
            # but SMART health data is still valid. Treat 4 as success and parse output.
            if e.returncode == 4 and e.stdout:
                try:
                    data = json.loads( e.stdout );
                    return self.parse_smart_json( data, drive );
                except json.JSONDecodeError:
                    return self.parse_smart_text( e.stdout, drive );
            
            # Try without JSON for other errors
            try:
                result = subprocess.run( 
                    ["sudo", "smartctl", "-a", f"/dev/{drive}"], 
                    capture_output=True, text=True 
                );
                
                # Handle exit code 4 in text mode as well
                if result.returncode in (0, 4):
                    return self.parse_smart_text( result.stdout, drive );
                else:
                    print( f"Error getting SMART data for {drive}: smartctl returned exit code {result.returncode}" );
                    return None;
            except subprocess.CalledProcessError as e:
                print( f"Error getting SMART data for {drive}: {e}" );
                return None;

    def parse_smart_json( self, data, drive ):
        """Parse JSON SMART data"""
        metrics = {
            'drive': drive,
            'model': data.get( 'model_name', 'Unknown' ),
            'serial': data.get( 'serial_number', 'Unknown' ),
            'capacity': data.get( 'user_capacity', {}).get( 'bytes', 0 ),
            'power_on_hours': 0,
            'power_cycles': 0,
            'reallocated_sectors': 0,
            'pending_sectors': 0,
            'offline_uncorrectable': 0,
            'temperature': 0,
            'available_spare': 100,
            'percentage_used': 0,
            'unsafe_shutdowns': 0,
            'media_errors': 0,
            'critical_warning': 0,
            'warning_temp_time': 0,
            'critical_temp_time': 0,
        };

        # Handle NVMe drives
        if 'nvme_smart_health_information_log' in data:
            nvme_data = data['nvme_smart_health_information_log'];
            metrics.update({
                'power_on_hours': nvme_data.get( 'power_on_hours', 0 ),
                'power_cycles': nvme_data.get( 'power_cycles', 0 ),
                'temperature': nvme_data.get( 'temperature', 0 ),
                'available_spare': nvme_data.get( 'available_spare', 100 ),
                'percentage_used': nvme_data.get( 'percentage_used', 0 ),
                'unsafe_shutdowns': nvme_data.get( 'unsafe_shutdowns', 0 ),
                'media_errors': nvme_data.get( 'media_errors', 0 ),
                'critical_warning': nvme_data.get( 'critical_warning', 0 ),
                'warning_temp_time': nvme_data.get( 'warning_temp_time', 0 ),
                'critical_temp_time': nvme_data.get( 'critical_temp_time', 0 ),
            });

        # Handle SATA drives  
        elif 'ata_smart_attributes' in data:
            attrs = data['ata_smart_attributes']['table'];
            attr_map = {
                5: 'reallocated_sectors',
                9: 'power_on_hours', 
                12: 'power_cycles',
                190: 'temperature',
                196: 'pending_sectors',
                198: 'offline_uncorrectable',
            };
            
            for attr in attrs:
                attr_id = attr.get( 'id' );
                if attr_id in attr_map:
                    metrics[attr_map[attr_id]] = attr.get( 'raw', {}).get( 'value', 0 );

        return metrics;

    def parse_smart_text( self, text, drive ):
        """Parse text SMART data as fallback"""
        metrics = {
            'drive': drive,
            'model': 'Unknown',
            'serial': 'Unknown', 
            'capacity': 0,
            'power_on_hours': 0,
            'power_cycles': 0,
            'reallocated_sectors': 0,
            'pending_sectors': 0,
            'offline_uncorrectable': 0,
            'temperature': 0,
            'available_spare': 100,
            'percentage_used': 0,
            'unsafe_shutdowns': 0,
            'media_errors': 0,
            'critical_warning': 0,
            'warning_temp_time': 0,
            'critical_temp_time': 0,
        };

        lines = text.split( '\n' );
        
        # Parse basic info
        for line in lines:
            if 'Device Model:' in line or 'Model Number:' in line:
                metrics['model'] = line.split( ':', 1 )[1].strip();
            elif 'Serial Number:' in line:
                metrics['serial'] = line.split( ':', 1 )[1].strip();
            elif 'User Capacity:' in line or 'Namespace 1 Size' in line:
                match = re.search( r'(\d+)\s+bytes', line );
                if match:
                    metrics['capacity'] = int( match.group( 1 ) );

        # Parse SMART attributes
        for line in lines:
            # SATA attributes
            if re.match( r'^\s*5\s+Reallocated_Sector_Ct', line ):
                metrics['reallocated_sectors'] = int( line.split()[-1] );
            elif re.match( r'^\s*9\s+Power_On_Hours', line ):
                metrics['power_on_hours'] = int( line.split()[-1] );
            elif re.match( r'^\s*12\s+Power_Cycle_Count', line ):
                metrics['power_cycles'] = int( line.split()[-1] );
            elif re.match( r'^\s*190\s+Airflow_Temperature', line ):
                metrics['temperature'] = int( line.split()[-1] );
            elif re.match( r'^\s*196\s+Reallocated_Event_Count', line ):
                metrics['pending_sectors'] = int( line.split()[-1] );
            elif re.match( r'^\s*198\s+Offline_Uncorrectable', line ):
                metrics['offline_uncorrectable'] = int( line.split()[-1] );

            # NVMe attributes
            elif 'Power On Hours:' in line:
                match = re.search( r'(\d+)', line );
                if match:
                    metrics['power_on_hours'] = int( match.group( 1 ) );
            elif 'Power Cycles:' in line:
                match = re.search( r'(\d+)', line );
                if match:
                    metrics['power_cycles'] = int( match.group( 1 ) );
            elif 'Temperature:' in line:
                match = re.search( r'(\d+)', line );
                if match:
                    metrics['temperature'] = int( match.group( 1 ) );
            elif 'Available Spare:' in line:
                match = re.search( r'(\d+)%', line );
                if match:
                    metrics['available_spare'] = int( match.group( 1 ) );
            elif 'Percentage Used:' in line:
                match = re.search( r'(\d+)%', line );
                if match:
                    metrics['percentage_used'] = int( match.group( 1 ) );
            elif 'Unsafe Shutdowns:' in line:
                match = re.search( r'(\d+)', line );
                if match:
                    metrics['unsafe_shutdowns'] = int( match.group( 1 ) );
            elif 'Media and Data Integrity Errors:' in line:
                match = re.search( r'(\d+)', line );
                if match:
                    metrics['media_errors'] = int( match.group( 1 ) );
            elif 'Critical Warning:' in line:
                match = re.search( r'0x([0-9a-fA-F]+)', line );
                if match:
                    metrics['critical_warning'] = int( match.group( 1 ), 16 );
            elif 'Warning  Comp. Temperature Time:' in line:
                match = re.search( r'(\d+)', line );
                if match:
                    metrics['warning_temp_time'] = int( match.group( 1 ) );
            elif 'Critical Comp. Temperature Time:' in line:
                match = re.search( r'(\d+)', line );
                if match:
                    metrics['critical_temp_time'] = int( match.group( 1 ) );

        return metrics;

    def load_state( self ):
        """Load previous state from JSON file"""
        if not STATE_FILE.exists():
            return {};
        
        try:
            with open( STATE_FILE, 'r' ) as f:
                return json.load( f );
        except ( json.JSONDecodeError, IOError ):
            return {};

    def save_state( self, state ):
        """Save current state to JSON file"""
        if not self.test_mode:
            try:
                with open( STATE_FILE, 'w' ) as f:
                    json.dump( state, f, indent=2 );
            except IOError as e:
                print( f"Error saving state: {e}" );

    def calculate_change( self, old_val, new_val ):
        """Calculate percentage change"""
        if old_val == 0:
            return float( 'inf' ) if new_val > 0 else 0;
        return ( ( new_val - old_val ) / abs( old_val ) ) * 100;

    def check_warnings( self, drive_data, old_data ):
        """Check for warning conditions and generate notifications"""
        drive = drive_data['drive'];
        
        # Define critical metrics to monitor
        critical_metrics = [
            ( 'reallocated_sectors', 'Reallocated Sectors' ),
            ( 'media_errors', 'Media/Data Integrity Errors' ),
            ( 'critical_warning', 'Critical Warning' ),
            ( 'warning_temp_time', 'Warning Temperature Time' ),
            ( 'critical_temp_time', 'Critical Temperature Time' ),
            ( 'unsafe_shutdowns', 'Unsafe Shutdowns' ),
        ];
        
        for metric, label in critical_metrics:
            old_val = old_data.get( metric, 0 );
            new_val = drive_data[metric];
                
            if new_val > old_val:
                pct_change = self.calculate_change( old_val, new_val );
                pct_str = f"{pct_change:.1f}%" if pct_change != float( 'inf' ) else "∞";
                
                warning_msg = f"Drive /dev/{drive}: {label} increased from {old_val} to {new_val} ({pct_str} change)";
                self.warnings.append( warning_msg );
                
        # Check available spare decrease
        old_spare = old_data.get( 'available_spare', 100 );
        new_spare = drive_data['available_spare'];
            
        if new_spare < old_spare:
            pct_change = self.calculate_change( old_spare, new_spare );
            warning_msg = f"Drive /dev/{drive}: Available Spare decreased from {old_spare}% to {new_spare}% ({pct_change:.1f}% change)";
            self.warnings.append( warning_msg );

    def send_notification( self, message, is_healthy=False ):
        """Send persistent notification using GUI dialog, MOTD, or fallback methods"""
        import os
        
        # Try GUI notification first if we have a display
        if os.environ.get( 'DISPLAY' ) and os.geteuid() != 0:
            try:
                import tkinter as tk
                from tkinter import messagebox
                
                # Create a root window but keep it hidden
                root = tk.Tk();
                root.withdraw();  # Hide the main window
                
                # Show appropriate dialog type
                if is_healthy:
                    messagebox.showinfo( "quiet_smart Status", message );
                else:
                    messagebox.showwarning( "quiet_smart Alert", message );
                
                # Clean up
                root.destroy();
                return;  # Success, exit early
                
            except ( ImportError, Exception ):
                pass;  # Fall through to other methods
                
        # Try MOTD for persistent alerts (especially useful when running as root)
        try:
            timestamp = datetime.now().strftime( "%Y-%m-%d %H:%M:%S" );
            motd_message = f"[{timestamp}] SMART ALERT: {message}\n";
            
            # Write to custom MOTD file
            motd_file = "/etc/motd.d/99-quiet-smart";
            
            # Create or append to MOTD file
            if os.path.exists( "/etc/motd.d/" ):
                # Ensure the file exists and has a header
                if not os.path.exists( motd_file ):
                    with open( motd_file, "w" ) as f:
                        f.write( "\n=== SMART Drive Alerts ===\n" );
                        
                with open( motd_file, "a" ) as f:
                    f.write( motd_message );
                print( f"Alert added to MOTD: {message}" );
            else:
                # Fallback to /etc/motd if motd.d doesn't exist
                with open( "/etc/motd", "a" ) as f:
                    f.write( motd_message );
                print( f"Alert added to /etc/motd: {message}" );
                
        except ( PermissionError, IOError ):
            # Final fallback to notify-send or console output
            try:
                subprocess.run( [
                    "notify-send", 
                    "--expire-time=0",
                    "--urgency=critical",
                    "quiet_smart Alert",
                    message
                ], check=True );
            except ( subprocess.CalledProcessError, FileNotFoundError ):
                print( f"⚠️  SMART ALERT: {message}" );

    def generate_report( self, all_data, previous_state ):
        """Generate human-readable report"""
        timestamp = datetime.now().strftime( "%Y%m%d_%H%M" );
        REPORT_DIR.mkdir( parents=True, exist_ok=True ); # Ensure directory exists
        report_file = REPORT_DIR / f"report_{timestamp}.txt";
        
        with open( report_file, 'w' ) as f:
            f.write( f"=== SMART Drive Report - {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ===\n\n" );
            
            for drive_data in all_data:
                drive = drive_data['drive'];
                old_data = previous_state.get( drive, {} );
                
                f.write( f"=== {drive_data['model']} ({drive}) ===\n" );
                f.write( f"Serial: {drive_data['serial']}\n" );
                f.write( f"Capacity: {drive_data['capacity'] // (1024**3)} GB\n" );
                
                # Key metrics
                metrics = [
                    ( 'power_on_hours', 'Power On Hours' ),
                    ( 'power_cycles', 'Power Cycles' ), 
                    ( 'reallocated_sectors', 'Reallocated Sectors' ),
                    ( 'pending_sectors', 'Pending Sectors' ),
                    ( 'temperature', 'Temperature' ),
                    ( 'available_spare', 'Available Spare %' ),
                    ( 'percentage_used', 'Percentage Used %' ),
                    ( 'unsafe_shutdowns', 'Unsafe Shutdowns' ),
                    ( 'media_errors', 'Media/Data Integrity Errors' ),
                    ( 'critical_warning', 'Critical Warning' ),
                ];
                
                for metric, label in metrics:
                    old_val = old_data.get( metric, 0 );
                    new_val = drive_data[metric];
                        
                    if old_val != new_val:
                        pct_change = self.calculate_change( old_val, new_val );
                        pct_str = f" ({pct_change:.1f}%)" if pct_change != float( 'inf' ) else " (∞%)";
                        f.write( f"{label}: {old_val} → {new_val}{pct_str}\n" );
                    else:
                        f.write( f"{label}: {new_val}\n" );
                        
                f.write( f"Health: {'Excellent' if drive_data['critical_warning'] == 0 else 'WARNING'}\n\n" );
                
        print( f"Report saved to: {report_file}" );
        return str( report_file );

    def monitor_drives( self ):
        """Main monitoring function"""
        print( f"Starting SMART monitoring{' (TEST MODE)' if self.test_mode else ''}..." );
        
        drives = self.get_drives();
        if not drives:
            print( "No drives found!" );
            return;
            
        print( f"Found drives: {', '.join(drives)}" );
        
        # Load previous state
        previous_state = self.load_state();
        current_state = {};
        all_data = [];
        
        # Collect current data
        for drive in drives:
            print( f"Collecting SMART data for {drive}..." );
            drive_data = self.get_smart_data( drive );
            
            if drive_data:
                all_data.append( drive_data );
                current_state[drive] = drive_data;
                
                # Check for warnings
                old_data = previous_state.get( drive, {} );
                self.check_warnings( drive_data, old_data );
            else:
                print( f"Failed to get data for {drive}" );
                
        # Generate report
        report_file = self.generate_report( all_data, previous_state );
        
        # Send notifications for warnings
        if self.warnings:
            print( f"\n{len(self.warnings)} warnings found:" );
            for warning in self.warnings:
                print( f"  - {warning}" );
                self.send_notification( warning );
        else:
            print( "\nNo warnings detected." );
            
            # Show healthy notification: 100% in test mode, 1/30 chance in normal mode
            if self.test_mode or random.randint( 1, 30 ) == 1:
                healthy_message = f"Media Healthy - No SMART Errors Found ({len(all_data)} drives monitored)";
                print( f"Showing healthy notification: {healthy_message}" );
                self.send_notification( healthy_message, is_healthy=True );
            
        # Save current state (not in test mode)
        if not self.test_mode:
            self.save_state( current_state );
        else:
            print( "\n(Test mode: state not saved)" );

def install_cron():
    """Install daily cron job"""
    cron = CronTab( user=True );
    
    # Remove existing job
    cron.remove_all( comment=CRON_COMMENT );
    
    # Add new job
    python_path = sys.executable;
    script_path = str( SCRIPT_DIR / "quiet_smart.py" );
    log_path = str( SCRIPT_DIR / "cron.log" );
    
    job = cron.new( command=f"{python_path} {script_path} >> {log_path} 2>&1", comment=CRON_COMMENT );
    job.setall( "0 9 * * *" );  # 9 AM daily
    
    cron.write();
    print( f"Cron job installed: Daily at 9:00 AM" );
    print( f"Command: {python_path} {script_path}" );
    print( f"Log file: {log_path}" );

def remove_cron():
    """Remove cron job"""
    cron = CronTab( user=True );
    removed = cron.remove_all( comment=CRON_COMMENT );
    cron.write();
    
    if removed:
        print( f"Removed {removed} cron job(s)" );
    else:
        print( "No cron jobs found to remove" );

def main():
    parser = argparse.ArgumentParser( 
        description="Monitor SMART drive health with notifications",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s              # Run monitoring once
  %(prog)s -c           # Install daily cron job  
  %(prog)s -d           # Remove cron job
  %(prog)s --test       # Test mode (simulate changes)
        """ );
    
    parser.add_argument( '-c', '--cron', action='store_true',
                        help='Install daily cron job' );
    parser.add_argument( '-d', '--delete', action='store_true', 
                        help='Delete cron job' );
    parser.add_argument( '--test', action='store_true',
                        help='Test mode - simulate changes from -1 baseline' );
    
    args = parser.parse_args();
    
    if args.cron:
        install_cron();
    elif args.delete:
        remove_cron();
    else:
        monitor = SMARTMonitor( test_mode=args.test );
        monitor.monitor_drives();

if __name__ == "__main__":
    main();