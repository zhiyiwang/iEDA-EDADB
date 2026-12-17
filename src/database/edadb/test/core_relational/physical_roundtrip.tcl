proc timed {label command} {
    set start [clock microseconds]
    uplevel 1 $command
    puts "ELAPSED_US\t$label\t[expr {[clock microseconds] - $start}]"
    flush stdout
}

set source_dir $::env(SOURCE)
timed tech_lef [list tech_lef_init -path [file join $source_dir tech.lef]]
if {![info exists ::env(EDADB_BENCH_COMBINED_LEF)] || $::env(EDADB_BENCH_COMBINED_LEF) ne "1"} {
    timed cells_lef [list lef_init -path [file join $source_dir cells.lef]]
}
switch -- $::env(MODE) {
    native {
        timed def_read [list def_init -path $::env(INPUT)]
        timed def_write [list def_save -path $::env(OUTPUT)]
    }
    write {
        def_init -path $::env(INPUT)
        timed db_write [list edadb_write -edadb_db_path $::env(DB)]
    }
    read {
        timed db_read [list edadb_read -edadb_db_path $::env(DB) -path $::env(INPUT)]
        def_save -path $::env(OUTPUT)
    }
    default {error "unknown MODE: $::env(MODE)"}
}
puts ROUND_COMPLETE
flow_exit
