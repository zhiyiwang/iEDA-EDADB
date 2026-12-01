if {![info exists ::env(SAVE_FLOOR_WINDOW)] || $::env(SAVE_FLOOR_WINDOW) ne "confirmed"} {
    error "quiet window not confirmed"
}
source $::env(DESIGN_TCL_SCRIPT_DIR)/DB_script/db_path_setting.tcl
source $::env(DESIGN_TCL_SCRIPT_DIR)/DB_script/db_init_lef.tcl
def_init -path $::env(INPUT_DEF)
set dest $::env(OUTPUT_DEF)
if {[file exists $dest]} {error "output is not new: $dest"}

set helper [open [list | $::env(SAVE_FLOOR_PYTHON) -I -S -c {
import os, sys, time
path = sys.argv[1]
parent = os.path.dirname(path)
print("ready", flush=True)
if input() != "sync":
    raise RuntimeError("sync request missing")
start = time.monotonic_ns()
for name, flags in ((path, os.O_RDWR | os.O_NOFOLLOW), (parent, os.O_RDONLY | os.O_DIRECTORY)):
    fd = os.open(name, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
elapsed = time.monotonic_ns() - start
print(elapsed, flush=True)
} $dest] r+]
fconfigure $helper -buffering line
if {[gets $helper] ne "ready"} {error "sync helper did not start"}
set start [clock microseconds]
def_save -path $dest
set saved [clock microseconds]
puts $helper sync
set posix_ns [gets $helper]
set returned [clock microseconds]
close $helper
if {![string is wideinteger -strict $posix_ns] || $posix_ns <= 0} {error "sync failed"}
puts "NATIVE_SYNC\t[expr {$saved - $start}]\t$posix_ns\t[expr {$returned - $start}]"
flow_exit
