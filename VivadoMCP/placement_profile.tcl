# Experimental read-only census. Never qualifies containers by REF_NAME/name.
proc pact_glob_escape {name} {
    return [string map {\\ \\\\ [ \\[ ] \\] * \\* ? \\?} $name]
}
proc pact_placement_report {} {
    set raw [get_cells -hier -quiet -filter {IS_PRIMITIVE && STATUS == UNPLACED && REF_NAME != GND && REF_NAME != VCC}]
    set certified 0; set macros 0; set rows {}
    foreach cell $raw {
        set name $cell; set name_ok 1
        if {[catch {set name [get_property NAME $cell]}] || $name eq ""} {set name_ok 0}
        set level {}; catch {set level [get_property PRIMITIVE_LEVEL $cell]}
        if {$level ne "MACRO"} {
            lappend rows [dict create name $name level $level certified 0 reason non_macro_unplaced]
            continue
        }
        incr macros
        if {!$name_ok} {
            lappend rows [dict create name $name level $level certified 0 reason missing_macro_name]
            continue
        }
        set ok 1; set physical 0; set sample {}; set reason {}
        set prefix "$name/"
        # Match full hierarchical NAME, then independently verify a literal
        # prefix plus slash boundary. Tcl glob metacharacters are escaped.
        set filter [list NAME =~ "[pact_glob_escape $name]/*"]
        if {[catch {set descendants [get_cells -hier -quiet -filter $filter]} reason]} {
            set descendants {}; set ok 0
        }
        if {![llength $descendants]} {set ok 0; set reason no_real_descendants}
        foreach descendant $descendants {
            set dn $descendant; set dl {}; set status {}
            if {[catch {
                set dn [get_property NAME $descendant]
                if {[string first $prefix $dn] != 0} {error {not a literal descendant}}
                set dl [get_property PRIMITIVE_LEVEL $descendant]
                if {$dl ne "MACRO"} {
                    # INTERNAL is not discarded. Unknown/missing levels block
                    # certification rather than being silently classified away.
                    if {$dl ni {LEAF INTERNAL}} {error {unknown physical descendant level}}
                    incr physical
                    set status [get_property STATUS $descendant]
                    if {$status ne "PLACED" || [get_property LOC $descendant] eq "" ||
                        [get_property BEL $descendant] eq ""} {
                        error {physical descendant lacks placement/LOC/BEL}
                    }
                }
            } detail]} {set ok 0; set reason [string range $detail 0 300]}
            if {[llength $sample]<4} {lappend sample [dict create name $dn level $dl status $status]}
        }
        if {$physical == 0} {set ok 0; if {$reason eq ""} {set reason no_physical_descendants}}
        if {$ok} {incr certified; set reason all_physical_descendants_placed}
        lappend rows [dict create name $name level $level certified $ok reason $reason physical_descendants $physical descendant_sample $sample]
    }
    return [dict create raw_unplaced [llength $raw] macro_unplaced $macros certified_macros $certified blocking_unplaced [expr {[llength $raw]-$certified}] diagnostics $rows]
}
