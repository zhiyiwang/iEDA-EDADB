/**
 * @file def_read_edadb.h
 * @author Zhiyi Wang (zhiyiwang@ict.ac.cn)
*/

#include "def_read_edadb.h"

#include <algorithm>
#include <array>
#include <deque>
#include <map>
#include <cstdlib>
#include <memory>
#include <vector>
#include <string>
#include <string_view>
#include <type_traits>
#include <utility>

#include "edadb.h"
#include "edadb_idb_schema.h"
#include "edadb_stage_timing.h"

namespace {

template <typename Function>
auto profileAdapterPhase(std::string_view phase, Function&& function)
{
    idb::edadb_adapter::stage_timing::DetailTimer detail(phase.data());
#if EDADB_ENABLE_PROFILING
    edadb::profiling::reset();
    auto result = [&]() {
        edadb::profiling::ScopedNamedTimer timer("phase_total");
        return std::forward<Function>(function)();
    }();
    const std::string operation = "read." + std::string(phase);
    edadb::profiling::report(std::cout, operation);
    return result;
#else
    static_cast<void>(phase);
    return std::forward<Function>(function)();
#endif
}

template <typename Store, typename KeyOf, typename RestoreRootFn>
bool readInInsertionOrder(bool ordered, KeyOf keyOf, RestoreRootFn restoreRoot)
{
    auto reader = edadb::makeReadAllOp<Store>(
        ordered ? edadb::ReadMode::OrderedCursor : edadb::ReadMode::Lookup);
    using Key = std::decay_t<decltype(keyOf(std::declval<Store&>()))>;
    std::map<Key, std::deque<std::unique_ptr<Store>>> pending;
    while (true) {
        auto row = std::make_unique<Store>();
        const int status = edadb::readNext(reader, row.get());
        if (status < 0) return false;
        if (status == 0) break;
        if (ordered) {
            pending[keyOf(*row)].push_back(std::move(row));
        } else if (!restoreRoot(std::move(row))) return false;
    }
    if (!ordered || pending.empty()) return true;
    using Meta = edadb::TypeMetaData<Store>;
    std::string columns;
    if constexpr (std::is_same_v<Store, idb::IdbGCellGrid>) {
        columns = "\"_direction\", \"_start\", \"_num\", \"_space\"";
    } else {
        columns = "\"" + std::string(Meta::column_names().front()) + "\"";
    }
    edadb::DbStatement keys;
    if (!edadb::DbManager::i().initStatement(keys) ||
        !keys.prepare("SELECT " + columns + " FROM \"" + Meta::table_name() + "\" ORDER BY rowid")) return false;
    while (true) {
        const auto step = keys.fetchStep();
        if (step == edadb::DbFetchStepResult::Done) return pending.empty();
        if (step != edadb::DbFetchStepResult::Row) return false;
        Key key{};
        if constexpr (std::is_same_v<Store, idb::IdbGCellGrid>) {
            for (int column = 0; column < 4; ++column)
                if (!keys.fetchColumn(column, &key[column])) return false;
        } else if (!keys.fetchColumn(0, &key)) return false;
        auto group = pending.find(key);
        if (group == pending.end() || !restoreRoot(std::move(group->second.front()))) return false;
        group->second.pop_front();
        if (group->second.empty()) pending.erase(group);
    }
}

template <typename Store, typename RestoreRootFn>
bool readShadowFamily(bool ordered, RestoreRootFn restoreRoot)
{
    bool insertion_scan = false;
    if constexpr (std::is_same_v<Store, edadb::Shadow<idb::IdbNet>>) {
        const char* flag = std::getenv("IEDA_EDADB_NET_INSERTION_SCAN");
        insertion_scan = flag && std::string_view(flag) == "1";
        if ((flag && !insertion_scan && std::string_view(flag) != "0")
            || (insertion_scan && (!ordered || edadb::Config::backend_type != edadb::DbBackendType::DUCKDB))) {
            std::cerr << "IEDA_EDADB_NET_INSERTION_SCAN=1 requires DuckDB and ordered mode\n";
            return false;
        }
    }
    if (!ordered) {
        auto reader = edadb::makeGenericQueryOp<Store>();
        if (reader.preparePredicate("ORDER BY \"_order_sd\"") < 0) return false;
        while (true) {
            Store row;
            const int status = edadb::readNext(reader, &row);
            if (status <= 0) return status == 0;
            if (!restoreRoot(row)) return false;
        }
    }
    auto reader = edadb::makeReadAllOp<Store>(edadb::ReadMode::OrderedCursor);
    if constexpr (edadb::Config::backend_type == edadb::DbBackendType::DUCKDB) {
        if (insertion_scan && !reader.useInsertionOrder()) return false;
    }
    std::vector<std::pair<uint64_t, std::unique_ptr<Store>>> rows;
    while (true) {
        auto row = std::make_unique<Store>();
        const int status = edadb::readNext(reader, row.get());
        if (status < 0) return false;
        if (status == 0) break;
        const auto order = row->_order_sd;
        rows.emplace_back(order, std::move(row));
    }
    std::stable_sort(rows.begin(), rows.end(), [](const auto& left, const auto& right) {
        return left.first < right.first;
    });
    for (auto& entry : rows) {
        if (!restoreRoot(*entry.second)) return false;
        entry.second.reset();
    }
    return true;
}

} // namespace

namespace idb {

#if EDADB_OUTPUT_DEBUG
#define EDADB_IDB_DEBUG_STREAM std::cout
#else
#define EDADB_IDB_DEBUG_STREAM if (true) {} else std::cout
#endif

DefReadEdadb::DefReadEdadb(IdbDefService* def_service) : DefRead(def_service)
{}



bool DefReadEdadb::createDbFromEdadb(const char* edadb_path, const char* path)
{
    edadb_adapter::stage_timing::Session timing("read");
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] DefReadEdadb::createDbFromEdadb edadb_path="
              << edadb_path << " def_path=" << path << std::endl;
    if (_def_service == nullptr) {
        std::cerr << "Error: DefReadEdadb::_def_service is nullptr" << std::endl;
        return false;
    }

    {
        edadb_adapter::stage_timing::ScopedTimer timer(edadb_adapter::stage_timing::Phase::Init);
        const bool helper_status = profileAdapterPhase("adapter.helper_init", [&]() {
            return edadb_adapter::EdadbIdbHelper::setIdbDefService(_def_service);
        });
        if (!helper_status) {
            std::cerr << "Error: DefReadEdadb::createDbFromEdadb failed to set IdbDefService!" << std::endl;
            return false;
        }

        const int init_status = profileAdapterPhase("adapter.init", [&]() {
            return edadb_adapter::initReadDb(edadb_path);
        });
        if (init_status < 0) {
            std::cerr << "Error: DefReadEdadb::createDbFromEdadb failed to initReadDb!" << std::endl;
            return false;
        }
    }

    {
        // Reading and iDB assembly remain interleaved; measure the complete loop once.
        edadb_adapter::stage_timing::ScopedTimer timer(edadb_adapter::stage_timing::Phase::Data);
        if (!createDbByEdadb(edadb_path)) {
            std::cerr << "Error: DefReadEdadb::createDbFromEdadb failed!" << std::endl;
            return false;
        }
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] DefReadEdadb::createDbFromEdadb completed" << std::endl;
  
    return true;
} // createDbFromEdadb







#define CHECK_READ_PROFILE(phase, call, msg)                \
    do {                                                      \
        const bool ok = profileAdapterPhase((phase), [&]() { \
            return (call);                                    \
        });                                                   \
        if (!ok) {                                            \
            std::cerr << (msg) << std::endl;                  \
            return false;                                     \
        }                                                     \
    } while (0)


bool DefReadEdadb::createDbByEdadb(const char* edadb_path) {
    const char* configured = std::getenv("IEDA_EDADB_READ_MODE");
    const std::string_view mode = configured ? configured : "lookup";
    if (mode != "lookup" && mode != "ordered") {
        std::cerr << "Invalid IEDA_EDADB_READ_MODE: expected lookup or ordered\n";
        return false;
    }
    _ordered_scan = mode == "ordered";
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] createDbByEdadb Design/Die/Row/TrackGrid/GCell/Via/Region/Instance/Pin/Blockage/Slot/Group/Fill/SpecialNet/Net enabled path="
              << edadb_path << std::endl;

    CHECK_READ_PROFILE("adapter.root.Design", readIdbDesign(), "DefReadEdadb::createDbByEdadb failed to read IdbDesign!");
    CHECK_READ_PROFILE("adapter.root.Die", readIdbDie(), "DefReadEdadb::createDbByEdadb failed to read IdbDie!");
    CHECK_READ_PROFILE("adapter.root.Row", readIdbRow(), "DefReadEdadb::createDbByEdadb failed to read IdbRow!");
    CHECK_READ_PROFILE("adapter.root.TrackGrid", readIdbTrackGrid(), "DefReadEdadb::createDbByEdadb failed to read readIdbTrackGrid!");
    CHECK_READ_PROFILE("adapter.root.GCellGrid", readIdbGCellGrid(), "DefReadEdadb::createDbByEdadb failed to read IdbGCellGrid!");
    CHECK_READ_PROFILE("adapter.root.Via", readIdbVia(), "DefReadEdadb::createDbByEdadb failed to read IdbVia!");
    CHECK_READ_PROFILE("adapter.root.Region", readIdbRegion(), "DefReadEdadb::createDbByEdadb failed to read IdbRegion!");
    CHECK_READ_PROFILE("adapter.root.Instance", readIdbInstance(), "DefReadEdadb::createDbByEdadb failed to read IdbInstance!");
    CHECK_READ_PROFILE("adapter.root.Pin", readIdbPin(), "DefReadEdadb::createDbByEdadb failed to read IdbPin!");
    CHECK_READ_PROFILE("adapter.root.Blockage", readIdbBlockage(), "DefReadEdadb::createDbByEdadb failed to read IdbBlockage!");
    CHECK_READ_PROFILE("adapter.root.Slot", readIdbSlot(), "DefReadEdadb::createDbByEdadb failed to read IdbSlot!");
    CHECK_READ_PROFILE("adapter.root.Group", readIdbGroup(), "DefReadEdadb::createDbByEdadb failed to read IdbGroup!");
    CHECK_READ_PROFILE("adapter.root.Fill", readIdbFill(), "DefReadEdadb::createDbByEdadb failed to read IdbFill!");
    CHECK_READ_PROFILE("adapter.root.SpecialNet", readIdbSpecialNet(), "DefReadEdadb::createDbByEdadb failed to read IdbSpecialNet!");
    CHECK_READ_PROFILE("adapter.root.Net", readIdbNet(), "DefReadEdadb::createDbByEdadb failed to read IdbNet!");



#if EDADB_OUTPUT_DEBUG
    std::cout << "DefReadEdadb::createDbByEdadb successfully read def data from EDADB database!" << std::endl;
#endif

    return true;
} // createDbByEdadb



bool DefReadEdadb::readIdbDesign() {
    auto design_reader = edadb::makeReadAllOp<idb::IdbDesign>(
        _ordered_scan ? edadb::ReadMode::OrderedCursor : edadb::ReadMode::Lookup);

    idb::IdbDesign got;
    const int read_count = edadb::readNext<idb::IdbDesign>(design_reader, &got);
    if (read_count <= 0) {
        std::cout << "DefReadEdadb::readIdbDesign failed to read!" << std::endl;
        return false;
    }

    IdbDesign* design = _def_service->get_design();
    if (design == nullptr) {
        std::cerr << "readIdbDesign failed: design is nullptr" << std::endl;
        return false;
    }

    design->set_design_name(got.get_design_name());
    design->set_version(got.get_version());

    IdbUnits* got_units = got.get_units();
    IdbUnits* units = design->get_units();
    if (got_units == nullptr || units == nullptr) {
        std::cerr << "readIdbDesign failed: units is nullptr" << std::endl;
        return false;
    }

    IdbLayout* layout = _def_service->get_layout();
    IdbUnits* lef_units = layout == nullptr ? nullptr : layout->get_units();
    if (lef_units != nullptr && got_units->get_micron_dbu() != lef_units->get_micron_dbu()) {
        std::cout << "Warning : Def DBU dismatch LEF DBU" << std::endl;
    }
    units->set_microns_dbu(got_units->get_micron_dbu());
    delete got_units;
    got.set_units(nullptr);

    IdbBusBitChars* got_bus_bit_chars = got.get_bus_bit_chars();
    if (got_bus_bit_chars == nullptr) {
        std::cerr << "readIdbDesign failed: bus_bit_chars is nullptr" << std::endl;
        return false;
    }
    delete design->get_bus_bit_chars();
    design->set_bus_bit_chars(got_bus_bit_chars);
    got.set_bus_bit_chars(nullptr);

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbDesign restored name="
              << design->get_design_name()
              << " version=" << design->get_version()
              << " micron_dbu="
              << (design->get_units() == nullptr ? -1 : design->get_units()->get_micron_dbu())
              << std::endl;

    return true;
}

bool DefReadEdadb::readIdbDie(void) {
    IdbLayout* layout = _def_service->get_layout();
    IdbDie* die = layout->get_die();
    if (die == nullptr) {
        std::cerr << "DefReadEdadb::IdbDie failed, die is nullptr!" << std::endl;
        return false;
    }

    auto die_reader = edadb::makeReadAllOp<edadb::Shadow<idb::IdbDie>>(
        _ordered_scan ? edadb::ReadMode::OrderedCursor : edadb::ReadMode::Lookup);
    edadb::Shadow<idb::IdbDie> die_sd;
    const int read_count = edadb::readNext<edadb::Shadow<idb::IdbDie>>(die_reader, &die_sd);
    if (read_count <= 0) {
        std::cout << "DefReadEdadb::readIdbDie failed to read!" << std::endl;
        return false;
    }

    die->reset();
    if (!die_sd.fromShadow(die)) {
        std::cerr << "DefReadEdadb::readIdbDie failed to restore shadow" << std::endl;
        return false;
    }
    die->set_bounding_box();

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbDie restored point_count="
              << die->get_points().size() << std::endl;
    return true;
}

bool DefReadEdadb::readIdbRow(void) {
    IdbLayout* layout = _def_service->get_layout();
    IdbRows* rows = layout->get_rows();
    if (rows == nullptr) {
        std::cerr << "DefReadEdadb::readIdbRow failed, rows is nullptr!" << std::endl;
        return false;
    }

    rows->reset();

    int32_t row_count = 0;
    if (!readShadowFamily<edadb::Shadow<idb::IdbRow>>(_ordered_scan, [&](auto& row_sd) {
        IdbRow* row = new IdbRow();
        if (!row_sd.fromShadow(row)) {
            delete row;
            std::cerr << "DefReadEdadb::readIdbRow failed to restore row shadow: "
                      << row_sd._name_sd << std::endl;
            return false;
        }

        rows->add_row_list(row);
        ++row_count;
        return true;
    })) {
        std::cerr << "DefReadEdadb::readIdbRow failed to restore family" << std::endl;
        return false;
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbRow restored row_count="
              << row_count << std::endl;
    return true;
}

bool DefReadEdadb::readIdbTrackGrid(void) {
    IdbLayout* layout = _def_service->get_layout();
    IdbTrackGridList* track_grid_list = layout->get_track_grid_list();
    if (track_grid_list == nullptr) {
        std::cerr << "DefReadEdadb::readIdbTrackGrid failed, track_grid_list is nullptr!" << std::endl;
        return false;
    }

    track_grid_list->reset();

    auto track_grid_reader = edadb::makeReadAllOp<edadb::Shadow<idb::IdbTrackGrid>>(
        _ordered_scan ? edadb::ReadMode::OrderedCursor : edadb::ReadMode::Lookup);

    int32_t track_grid_count = 0;
    while (true) {
        edadb::Shadow<idb::IdbTrackGrid> track_grid_sd;
        const int read_count = edadb::readNext<edadb::Shadow<idb::IdbTrackGrid>>(track_grid_reader, &track_grid_sd);
        if (read_count == 0) {
            break;
        }
        if (read_count < 0) {
            std::cout << "DefReadEdadb::readIdbTrackGrid failed to read!" << std::endl;
            return false;
        }

        IdbTrackGrid* track_grid = new IdbTrackGrid();
        if (!track_grid_sd.fromShadow(track_grid)) {
            delete track_grid;
            std::cerr << "DefReadEdadb::readIdbTrackGrid failed to restore track grid shadow" << std::endl;
            return false;
        }

        track_grid_list->add_track_grid(track_grid);
        ++track_grid_count;
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbTrackGrid restored track_grid_count="
              << track_grid_count << std::endl;
    return true;
}

bool DefReadEdadb::readIdbGCellGrid(void) {
    IdbLayout* layout = _def_service->get_layout();  // Lef
    IdbGCellGridList* gcell_grid_list = layout->get_gcell_grid_list();
    if (gcell_grid_list == nullptr) {
        std::cerr << "DefReadEdadb::readIdbGCellGrid failed, gcell_grid_list is nullptr!" << std::endl;
        return false;
    }

    gcell_grid_list->clear();

    int32_t gcell_grid_count = 0;
    if (!readInInsertionOrder<idb::IdbGCellGrid>(_ordered_scan,
            [](auto& row) { return std::array<int32_t, 4>{static_cast<int32_t>(row.get_direction()), row.get_start(), row.get_num(), row.get_space()}; }, [&](auto owned) {

        gcell_grid_list->add_gcell_grid(owned.release());
        ++gcell_grid_count;
        return true;
    })) {
        return false;
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbGCellGrid restored gcell_grid_count="
              << gcell_grid_count << std::endl;
    return true;
}

bool DefReadEdadb::readIdbVia(void) {
    IdbDesign* design = _def_service->get_design();  // Def
    if (design == nullptr) {
        std::cerr << "DefReadEdadb::readIdbVia failed, design is nullptr!" << std::endl;
        return false;
    }

    IdbVias* via_list = design->get_via_list();
    if (via_list == nullptr) {
        std::cerr << "DefReadEdadb::readIdbVia failed, via_list is nullptr!" << std::endl;
        return false;
    }

    int32_t via_count = 0;
    if (!readInInsertionOrder<idb::IdbVia>(_ordered_scan,
            [](auto& row) { return row.get_name(); }, [&](auto owned) {

#if EDADB_OUTPUT_DEBUG
        IdbViaMaster* via_master = owned->get_instance();
        if (via_master->is_fix()) {
            std::string fixed_geometry = owned->get_name();
            uint32_t fixed_idx = 0;
            for (IdbViaMasterFixed* fixed : via_master->get_master_fixed_list()) {
                fixed_geometry += "|" + std::to_string(fixed_idx++) + ":" + fixed->get_layer()->get_name() + ":";
                uint32_t rect_idx = 0;
                for (IdbRect* rect : fixed->get_rect_list()) {
                    if (rect_idx > 0) {
                        fixed_geometry += ";";
                    }
                    fixed_geometry += std::to_string(rect_idx++) + "="
                                      + std::to_string(rect->get_low_x()) + ","
                                      + std::to_string(rect->get_low_y()) + ","
                                      + std::to_string(rect->get_high_x()) + ","
                                      + std::to_string(rect->get_high_y());
                }
            }
            EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbVia fixed_geometry="
                                   << fixed_geometry << std::endl;
        }
#endif

        via_list->add_via(owned.release());
        ++via_count;
        return true;
    })) {
        return false;
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbVia restored via_count="
              << via_count << std::endl;
    return true;
}

bool DefReadEdadb::readIdbRegion(void) {
    IdbDesign* design = _def_service->get_design();  // def
    if (design == nullptr) {
        std::cerr << "DefReadEdadb::readIdbRegion failed, design is nullptr!" << std::endl;
        return false;
    }

    IdbRegionList* region_list = design->get_region_list();
    if (region_list == nullptr) {
        std::cerr << "DefReadEdadb::readIdbRegion failed, region_list is nullptr!" << std::endl;
        return false;
    }

    region_list->reset();

    int32_t region_count = 0;
    if (!readInInsertionOrder<idb::IdbRegion>(_ordered_scan,
            [](auto& row) { return row.get_name(); }, [&](auto owned) {

        region_list->add_region(owned.release());
        ++region_count;
        return true;
    })) {
        region_list->reset();
        return false;
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbRegion restored region_count="
              << region_count << std::endl;
    return true;
}

bool DefReadEdadb::readIdbSlot(void) {
    IdbDesign* design = _def_service->get_design();  // def
    if (design == nullptr) {
        std::cerr << "DefReadEdadb::readIdbSlot failed, design is nullptr!" << std::endl;
        return false;
    }

    IdbSlotList* slot_list = design->get_slot_list();
    if (slot_list == nullptr) {
        std::cerr << "DefReadEdadb::readIdbSlot failed, slot_list is nullptr!" << std::endl;
        return false;
    }

    slot_list->reset();

    int32_t slot_count = 0;
    if (!readShadowFamily<edadb::Shadow<idb::IdbSlot>>(_ordered_scan, [&](auto& slot_sd) {
        IdbSlot* slot = slot_list->add_slot();
        if (!slot_sd.fromShadow(slot)) {
            slot_list->reset();
            std::cerr << "DefReadEdadb::readIdbSlot failed to restore slot shadow" << std::endl;
            return false;
        }
        ++slot_count;
        return true;
    })) {
        slot_list->reset();
        std::cerr << "DefReadEdadb::readIdbSlot failed to restore family" << std::endl;
        return false;
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbSlot restored slot_count="
              << slot_count << std::endl;
    return true;
}

bool DefReadEdadb::readIdbGroup(void) {
    IdbDesign* design = _def_service->get_design();  // def
    if (design == nullptr) {
        std::cerr << "DefReadEdadb::readIdbGroup failed, design is nullptr!" << std::endl;
        return false;
    }

    IdbGroupList* group_list = design->get_group_list();
    if (group_list == nullptr) {
        std::cerr << "DefReadEdadb::readIdbGroup failed, group_list is nullptr!" << std::endl;
        return false;
    }

    group_list->reset();

    int32_t group_count = 0;
    if (!readInInsertionOrder<edadb::Shadow<idb::IdbGroup>>(_ordered_scan,
            [](auto& row) { return row._group_name_sd; }, [&](auto owned) {

        IdbGroup* group = group_list->add_group(owned->_group_name_sd);
        if (!owned->fromShadow(group)) {
            group_list->reset();
            std::cerr << "DefReadEdadb::readIdbGroup failed to restore group shadow" << std::endl;
            return false;
        }
        ++group_count;
        return true;
    })) {
        group_list->reset();
        return false;
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbGroup restored group_count="
              << group_count << std::endl;
    return true;
}

bool DefReadEdadb::readIdbFill(void) {
    IdbDesign* design = _def_service->get_design();  // def
    if (design == nullptr) {
        std::cerr << "DefReadEdadb::readIdbFill failed, design is nullptr!" << std::endl;
        return false;
    }

    IdbFillList* fill_list = design->get_fill_list();
    if (fill_list == nullptr) {
        std::cerr << "DefReadEdadb::readIdbFill failed, fill_list is nullptr!" << std::endl;
        return false;
    }

    fill_list->reset();

    auto fill_reader = edadb::makeReadAllOp<edadb::Shadow<idb::IdbFill>>(
        _ordered_scan ? edadb::ReadMode::OrderedCursor : edadb::ReadMode::Lookup);
    int32_t fill_count = 0;
    while (true) {
        edadb::Shadow<idb::IdbFill> fill_sd;
        const int read_count = edadb::readNext<edadb::Shadow<idb::IdbFill>>(fill_reader, &fill_sd);
        if (read_count == 0) {
            break;
        }
        if (read_count < 0) {
            fill_list->reset();
            std::cout << "DefReadEdadb::readIdbFill failed to read!" << std::endl;
            return false;
        }

        IdbFill* fill = new IdbFill();
        if (!fill_sd.fromShadow(fill)) {
            delete fill;
            fill_list->reset();
            std::cerr << "DefReadEdadb::readIdbFill failed to restore fill shadow" << std::endl;
            return false;
        }
        fill_list->add_fill(fill);
        ++fill_count;
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbFill restored fill_count="
              << fill_count << std::endl;
    return true;
}

bool DefReadEdadb::readIdbInstance(void) {
    IdbDesign* design = _def_service->get_design();  // Def
    if (design == nullptr) {
        std::cerr << "DefReadEdadb::readIdbInstance failed, design is nullptr!" << std::endl;
        return false;
    }

    IdbInstanceList* instance_list = design->get_instance_list();
    if (instance_list == nullptr) {
        std::cerr << "DefReadEdadb::readIdbInstance failed, instance_list is nullptr!" << std::endl;
        return false;
    }

    instance_list->reset();

    int32_t instance_count = 0;
    if (!readShadowFamily<edadb::Shadow<idb::IdbInstance>>(_ordered_scan, [&](auto& inst_sd) {
        IdbInstance* inst = new IdbInstance();
        if (!inst_sd.fromShadow(inst)) {
            delete inst;
            std::cerr << "DefReadEdadb::readIdbInstance failed to restore instance shadow" << std::endl;
            return false;
        }

        instance_list->add_instance(inst);
        ++instance_count;

        if (instance_list->get_num() % 1000 == 0) {
            std::cout << "-" << std::flush;
            if (instance_list->get_num() % 100000 == 0) {
                std::cout << std::endl;
            }
        }
        return true;
    })) {
        std::cerr << "DefReadEdadb::readIdbInstance failed to restore family" << std::endl;
        return false;
    }

    if (instance_count >= 1000) {
        std::cout << std::endl;
    }
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbInstance restored instance_count="
              << instance_count << std::endl;
    return true;
}

bool DefReadEdadb::readIdbPin(void) {
    IdbDesign* design = _def_service->get_design();  // Def
    if (design == nullptr) {
        std::cerr << "DefReadEdadb::readIdbPin failed, design is nullptr!" << std::endl;
        return false;
    }

    IdbPins* pin_list = design->get_io_pin_list();
    if (pin_list == nullptr) {
        std::cerr << "DefReadEdadb::readIdbPin failed, pin_list is nullptr!" << std::endl;
        return false;
    }

    pin_list->reset();

    int32_t pin_count = 0;
    if (!readShadowFamily<edadb::Shadow<idb::IdbPin>>(_ordered_scan, [&](auto& pin_sd) {
        IdbPin* pin = new IdbPin();
        if (!pin_sd.fromShadow(pin)) {
            delete pin;
            pin_list->reset();
            std::cerr << "DefReadEdadb::readIdbPin failed to restore pin" << std::endl;
            return false;
        }
        pin_list->add_pin_list(pin);

        ++pin_count;
        return true;
    })) {
        pin_list->reset();
        std::cerr << "DefReadEdadb::readIdbPin failed to restore family" << std::endl;
        return false;
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbPin restored pin_count="
              << pin_count << std::endl;
    return true;
}

bool DefReadEdadb::readIdbBlockage(void) {
    IdbDesign* design = _def_service->get_design();  // Def
    if (design == nullptr) {
        std::cerr << "DefReadEdadb::readIdbBlockage failed, design is nullptr!" << std::endl;
        return false;
    }

    IdbBlockageList* blockage_list = design->get_blockage_list();
    if (blockage_list == nullptr) {
        std::cerr << "DefReadEdadb::readIdbBlockage failed, blockage_list is nullptr!" << std::endl;
        return false;
    }

    blockage_list->reset();

    auto blockage_reader = edadb::makeReadAllOp<edadb::Shadow<idb::IdbBlockage>>(
        _ordered_scan ? edadb::ReadMode::OrderedCursor : edadb::ReadMode::Lookup);
    int32_t blockage_count = 0;
    while (true) {
        edadb::Shadow<idb::IdbBlockage> blockage_sd;
        const int read_count = edadb::readNext<edadb::Shadow<idb::IdbBlockage>>(blockage_reader, &blockage_sd);
        if (read_count == 0) {
            break;
        }
        if (read_count < 0) {
            blockage_list->reset();
            std::cout << "DefReadEdadb::readIdbBlockage failed to read!" << std::endl;
            return false;
        }

        IdbBlockage* blockage = nullptr;
        if (blockage_sd._type_sd == idb::IdbBlockage::IdbBlockageType::kRoutingBlockage) {
            blockage = blockage_list->add_blockage_routing(blockage_sd._layer_name_sd);
        } else if (blockage_sd._type_sd == idb::IdbBlockage::IdbBlockageType::kPlacementBlockage) {
            blockage = blockage_list->add_blockage_placement();
        } else {
            blockage_list->reset();
            std::cerr << "DefReadEdadb::readIdbBlockage failed, unknown blockage type" << std::endl;
            return false;
        }

        if (!blockage_sd.fromShadow(blockage)) {
            blockage_list->reset();
            std::cerr << "DefReadEdadb::readIdbBlockage failed to restore blockage shadow" << std::endl;
            return false;
        }

        if (blockage->get_type() == idb::IdbBlockage::IdbBlockageType::kRoutingBlockage) {
            auto* routing_blockage = dynamic_cast<idb::IdbRoutingBlockage*>(blockage);
            EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbBlockage routing layer=" << routing_blockage->get_layer_name()
                                   << " slots=" << routing_blockage->is_slots()
                                   << " fills=" << routing_blockage->is_fills()
                                   << " pushdown=" << routing_blockage->is_pushdown()
                                   << " except_pgnet=" << routing_blockage->is_except_pgnet()
                                   << " instance=" << routing_blockage->get_instance_name()
                                   << " min_spacing=" << routing_blockage->get_min_spacing()
                                   << " effective_width=" << routing_blockage->get_effective_width() << std::endl;
        } else {
            auto* placement_blockage = dynamic_cast<idb::IdbPlacementBlockage*>(blockage);
            EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbBlockage placement soft=" << placement_blockage->is_soft()
                                   << " partial=" << placement_blockage->is_partial()
                                   << " max_density=" << placement_blockage->get_max_density()
                                   << " pushdown=" << placement_blockage->is_pushdown()
                                   << " instance=" << placement_blockage->get_instance_name() << std::endl;
        }

        ++blockage_count;
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbBlockage restored blockage_count="
              << blockage_count << std::endl;
    return true;
}


bool DefReadEdadb::readIdbSpecialNet(void) {
    IdbDesign* design = _def_service->get_design();  // Def
    if (design == nullptr) {
        std::cerr << "DefReadEdadb::readIdbSpecialNet failed, design is nullptr!" << std::endl;
        return false;
    }

    IdbSpecialNetList* net_list = design->get_special_net_list();
    if (net_list == nullptr) {
        std::cerr << "DefReadEdadb::readIdbSpecialNet failed, required list is nullptr!" << std::endl;
        return false;
    }

    net_list->reset();

#if EDADB_OUTPUT_DEBUG
    int32_t special_net_count = 0;
    int32_t segment_count = 0;
    int32_t styled_segment_count = 0;
    int32_t shield_wire_count = 0;
#endif
    if (!readInInsertionOrder<edadb::Shadow<idb::IdbSpecialNet>>(_ordered_scan,
            [](const auto& row) { return row._net_name_sd; }, [&](auto owned) {
        auto& special_net_sd = *owned;
        IdbSpecialNet* special_net = net_list->add_net(special_net_sd._net_name_sd);
        if (special_net == nullptr) {
            std::cerr << "DefReadEdadb::readIdbSpecialNet failed to create special net: "
                      << special_net_sd._net_name_sd << std::endl;
            net_list->reset();
            return false;
        }
        if (!special_net_sd.fromShadow(special_net)) {
            net_list->reset();
            return false;
        }
#if EDADB_OUTPUT_DEBUG
        segment_count += special_net_sd.getSegmentCount();
        for (IdbSpecialWire* wire : special_net->get_wire_list()->get_wire_list()) {
            if (wire->get_wire_state() == IdbWiringStatement::kShield) {
                ++shield_wire_count;
            }
            for (IdbSpecialWireSegment* segment : wire->get_segment_list()) {
                if (segment->get_style() >= 0) {
                    ++styled_segment_count;
                }
            }
        }
#endif

#if EDADB_OUTPUT_DEBUG
        ++special_net_count;
#endif
        return true;
    })) {
        net_list->reset();
        std::cerr << "DefReadEdadb::readIdbSpecialNet failed to restore family" << std::endl;
        return false;
    }

#if EDADB_OUTPUT_DEBUG
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbSpecialNet restored special_net_count="
              << special_net_count << " segment_count=" << segment_count
              << " styled_segment_count=" << styled_segment_count
              << " shield_wire_count=" << shield_wire_count << std::endl;
#endif
    return true;
} // readIdbSpecialNet

bool DefReadEdadb::readIdbNet(void) {
    IdbDesign* design = _def_service->get_design();  // Def
    if (design == nullptr) {
        std::cerr << "DefReadEdadb::readIdbNet failed, design is nullptr!" << std::endl;
        return false;
    }

    IdbNetList* net_list = design->get_net_list();
    if (net_list == nullptr) {
        std::cerr << "DefReadEdadb::readIdbNet failed, net_list is nullptr!" << std::endl;
        return false;
    }

    net_list->reset();

#if EDADB_OUTPUT_DEBUG
    int32_t net_count = 0;
    int32_t segment_count = 0;
    int32_t via_count = 0;
    int32_t virtual_point_count = 0;
    int32_t multi_via_segment_count = 0;
#endif
    edadb_adapter::NetReferences references;
    if (!readShadowFamily<edadb::Shadow<idb::IdbNet>>(_ordered_scan, [&](auto& net_sd) {
        IdbNet* net = net_list->add_net(net_sd._net_name_sd);
        if (net == nullptr) {
            std::cout << "Create Net Error..." << std::endl;
            net_list->reset();
            return false;
        }

        if (!net_sd.restore(net, _ordered_scan, nullptr, _ordered_scan ? &references : nullptr)) {
            net_list->reset();
            return false;
        }
#if EDADB_OUTPUT_DEBUG
        segment_count += net_sd.getSegmentCount();
        for (IdbRegularWire* wire : net->get_wire_list()->get_wire_list()) {
            for (IdbRegularWireSegment* segment : wire->get_segment_list()) {
                std::vector<IdbVia*> via_list = segment->get_via_list();
                via_count += via_list.size();
                if (via_list.size() > 1) {
                    ++multi_via_segment_count;
                }
                for (IdbCoordinate<int32_t>* point : segment->get_point_list()) {
                    if (segment->is_virtual(point)) {
                        ++virtual_point_count;
                    }
                }
            }
        }
#endif

#if EDADB_OUTPUT_DEBUG
        ++net_count;
#endif
        return true;
    })) {
        net_list->reset();
        std::cerr << "DefReadEdadb::readIdbNet failed to restore family" << std::endl;
        return false;
    }

#if EDADB_OUTPUT_DEBUG
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] readIdbNet restored net_count="
              << net_count << " segment_count=" << segment_count
              << " via_count=" << via_count
              << " virtual_point_count=" << virtual_point_count
              << " multi_via_segment_count=" << multi_via_segment_count << std::endl;
#endif
    return true;
} // readIdbNet

#undef EDADB_IDB_DEBUG_STREAM

} // namespace idb
