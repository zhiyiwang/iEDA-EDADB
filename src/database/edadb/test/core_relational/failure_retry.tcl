source $::env(DESIGN_TCL_SCRIPT_DIR)/DB_script/db_path_setting.tcl
source $::env(DESIGN_TCL_SCRIPT_DIR)/DB_script/db_init_lef.tcl
def_init -path $::env(INPUT_DEF)
if {![file isfile $::env(POPULATED_DB)] || [file exists $::env(RETRY_DB)]} {
  error "expected a populated reference DB and a fresh retry path"
}
if {![catch {edadb_write -edadb_db_path $::env(POPULATED_DB)}]} {
  error "overwriting an existing DuckDB file must fail"
}
edadb_write -edadb_db_path $::env(RETRY_DB)
if {![file isfile $::env(RETRY_DB)]} {
  error "retry did not save to the requested file"
}
puts "EDADB_RETRY_OK"
flow_exit
