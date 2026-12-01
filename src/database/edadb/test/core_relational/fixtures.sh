#!/usr/bin/env bash
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../run_idb_roundtrip_regression.sh"
dest=$(realpath -m "${1:?fresh fixture directory under /tmp}")
[[ "$dest" == /tmp/* ]]
mkdir "$dest"
cp "$BASE_DEF" "$dest/default_ipl.def"
cp "$ROUTED_DEF" "$dest/routed_irt.def"
for family in design_fields design_fallback die_polygon pin_derived; do
    "generate_${family}_fixture" "$BASE_DEF" "$dest/$family.def"
done
generate_aux_optional_fixture "$BASE_DEF" "$dest/aux_optional.def"
for family in pin_writer pin_branches group_branches; do
    "generate_${family}_fixture" "$dest/aux_optional.def" "$dest/$family.def"
done
generate_special_net_branch_fixture "$dest/aux_optional.def" "$dest/special_net_branches.def"
generate_instance_branch_fixture "$dest/aux_optional.def" "$dest/instance_branches.def"
generate_via_branch_fixture "$BASE_DEF" "$dest/via_branches.def"
generate_grid_branch_fixture "$ROUTED_DEF" "$dest/grid_branches.def"
generate_net_branch_fixture "$ROUTED_DEF" "$dest/net_branches.def"
(cd "$dest" && sha256sum *.def)
