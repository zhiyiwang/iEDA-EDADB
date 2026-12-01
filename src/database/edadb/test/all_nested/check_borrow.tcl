source $::env(DESIGN_TCL_SCRIPT_DIR)/DB_script/db_path_setting.tcl
source $::env(DESIGN_TCL_SCRIPT_DIR)/DB_script/db_init_lef.tcl
set input $::env(INPUT_DEF)
if {$::env(OWNER_TEST) eq "memory"} {
    def_init -path $input
    set ::env(NI_FAIL_PIN_FLUSH) 1
    if {![catch {edadb_write -edadb_db_path :memory:}]} {error "expected interrupted memory write"}
    unset ::env(NI_FAIL_PIN_FLUSH)
    edadb_write -edadb_db_path :memory:
    if {![catch {edadb_write -edadb_db_path :memory:}]} {error "retried design did not survive on borrowed connection"}
    puts "BORROWED_MEMORY_KEY_RETAINED"
} else {
    set path $::env(EDADB_DB_PATH)
    edadb_read -edadb_db_path $path -path $input
    if {![catch {edadb_write -edadb_db_path :memory:}]} {error "expected duplicate design on borrowed connection"}
    set open_db 0
    foreach fd [glob -nocomplain /proc/self/fd/*] {
        if {![catch {file readlink $fd} target] && $target eq $path} {incr open_db}
    }
    if {!$open_db} {error "writer closed borrowed file"}
    puts "BORROWED_FILE_STILL_OPEN"
}
def_save -path $::env(OUTPUT_DEF)
puts "OWNER_OK"
flow_exit
