source $::env(DESIGN_TCL_SCRIPT_DIR)/DB_script/db_path_setting.tcl
source $::env(DESIGN_TCL_SCRIPT_DIR)/DB_script/db_init_lef.tcl
switch -- $::env(PB_MODE) {
    native {
        def_init -path $::env(INPUT_DEF)
        def_save -path $::env(OUTPUT_DEF)
    }
    write {
        def_init -path $::env(INPUT_DEF)
        edadb_write -edadb_db_path $::env(EDADB_DB_PATH)
    }
    read {
        edadb_read -edadb_db_path $::env(EDADB_DB_PATH) -path $::env(INPUT_DEF)
        def_save -path $::env(OUTPUT_DEF)
    }
    default { error "unknown PB_MODE" }
}
puts "PB_OK"
flow_exit
