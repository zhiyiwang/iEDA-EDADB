/**
 * @file def_read_edadb.h
 * @author Zhiyi Wang (zhiyiwang@aliyun.com)
 * @brief  def read from edadb database
 * @version 0.1
 */

#include "def_write_edadb.h"

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <limits>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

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
    const std::string operation = "write." + std::string(phase);
    edadb::profiling::report(std::cout, operation);
    return result;
#else
    static_cast<void>(phase);
    return std::forward<Function>(function)();
#endif
}

} // namespace

namespace idb {

#if EDADB_OUTPUT_DEBUG
#define EDADB_IDB_DEBUG_STREAM std::cout
#else
#define EDADB_IDB_DEBUG_STREAM if (true) {} else std::cout
#endif

DefWriteEdadb::DefWriteEdadb(IdbDefService* def_service, DefWriteType type) : DefWrite(def_service, type)
{}


bool DefWriteEdadb::writeDb2Edadb(const char* edadb_path) {
    edadb_adapter::stage_timing::Session timing("write");
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] DefWriteEdadb::writeDb2Edadb edadb_path="
              << edadb_path << " type=" << static_cast<int>(_type) << std::endl;
    if (_def_service == nullptr) {
        std::cerr << "Error: DefWriteEdadb::_def_service is nullptr" << std::endl;
        return false;
    }

    bool snapshot_transaction = false;
#ifdef EDADB_BACKEND_DUCKDB
    struct OwnedFileConnection {
        bool owned;
        ~OwnedFileConnection() { if (owned) edadb::closeDatabase(); }
    } connection{edadb_path && std::string_view(edadb_path) != ":memory:" && !edadb::DbManager::i().isConnected()};
    if (connection.owned && *edadb_path) {
        const char* mode = std::getenv("IEDA_EDADB_SNAPSHOT_TXN");
        if (mode && std::string_view(mode) != "single" && std::string_view(mode) != "split") {
            std::cerr << "Invalid IEDA_EDADB_SNAPSHOT_TXN; expected single or split\n";
            return false;
        }
        std::error_code error;
        snapshot_transaction = (!mode || std::string_view(mode) == "single")
            && std::filesystem::symlink_status(edadb_path, error).type() == std::filesystem::file_type::not_found;
    }
#endif

    const int init_status = profileAdapterPhase("adapter.init", [&]() {
        return edadb_adapter::initWriteDb(edadb_path, snapshot_transaction);
    });
    if (init_status < 0) {
        std::cerr << "Error: DefWriteEdadb::writeDb2Edadb failed to initWriteDb!" << std::endl;
        return false;
    } 


    {
        // P4: one design transaction; conversion, commit/rollback and cleanup stay in Data.
        edadb_adapter::stage_timing::ScopedTimer timer(edadb_adapter::stage_timing::Phase::Data);
        const bool begin_status = snapshot_transaction || profileAdapterPhase("adapter.transaction.begin", [&]() {
            return edadb::beginTransaction();
        });
        if (!begin_status) {
            std::cerr << "Error: DefWriteEdadb::writeDb2Edadb failed to begin design transaction!" << std::endl;
            return false;
        }

        bool write_status = false;
        switch (_type) {
          case DefWriteType::kChip: {
            write_status = writeChip2Edadb();
            break;
          }
          case DefWriteType::kSynthesis: {
            write_status = writeDbSynthesis2Edadb();
            break;
          }
          case DefWriteType::kFloorplan:
          case DefWriteType::kGlobalPlace:
          case DefWriteType::kDetailPlace:
          case DefWriteType::kGlobalRouting:
          case DefWriteType::kDetailRouting: {
            write_status = writeChip2Edadb();
            break;
          }
          case DefWriteType::kLef: {
            //EDADB_TODO: implement LEF-to-EDADB persistence when LEF schema is defined.
            write_status = writeLef2Edadb();
            break;
          }

          default: {
            write_status = writeChip2Edadb();
            break;
          }
        }

        if (!write_status) {
            if (!profileAdapterPhase("adapter.transaction.rollback", [&]() {
                    return edadb::rollbackTransaction();
                })) {
                std::cerr << "Error: DefWriteEdadb::writeDb2Edadb failed to rollback design transaction!" << std::endl;
            }
            return false;
        }

        if (!profileAdapterPhase("adapter.transaction.commit", [&]() {
                return edadb::commitTransaction();
            })) {
            std::cerr << "Error: DefWriteEdadb::writeDb2Edadb failed to commit design transaction!" << std::endl;
            if (!edadb::rollbackTransaction()) {
                std::cerr << "Error: DefWriteEdadb::writeDb2Edadb failed to rollback design transaction!" << std::endl;
            }
            return false;
        }
    }
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] DefWriteEdadb::writeDb2Edadb completed" << std::endl;
    return true;
} // writeDbToEdadb


bool DefWriteEdadb::writeChip2Edadb() {
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeChip2Edadb Design/Die/Row/TrackGrid/GCell/Via/Instance/Pin/Blockage/Region/Slot/Group/Fill/SpecialNet/Net enabled"
              << std::endl;
    if (profileAdapterPhase("adapter.root.Design", [&]() { return writeIdbDesign(); }) != kDbSuccess) {
        return false;
    }
    if (profileAdapterPhase("adapter.root.Die", [&]() { return writeIdbDie(); }) != kDbSuccess) {
        return false;
    }
    if (profileAdapterPhase("adapter.root.Row", [&]() { return writeIdbRow(); }) != kDbSuccess) {
        return false;
    }
    if (profileAdapterPhase("adapter.root.TrackGrid", [&]() { return writeIdbTrackGrid(); }) != kDbSuccess) {
        return false;
    }
    if (profileAdapterPhase("adapter.root.GCellGrid", [&]() { return writeIdbGCellGrid(); }) != kDbSuccess) {
        return false;
    }
    if (profileAdapterPhase("adapter.root.Via", [&]() { return writeIdbVia(); }) != kDbSuccess) {
        return false;
    }
    if (profileAdapterPhase("adapter.root.Instance", [&]() { return writeIdbInstance(); }) != kDbSuccess) {
        return false;
    }
    if (profileAdapterPhase("adapter.root.Pin", [&]() { return writeIdbPin(); }) != kDbSuccess) {
        return false;
    }
    if (profileAdapterPhase("adapter.root.Blockage", [&]() { return writeIdbBlockage(); }) != kDbSuccess) {
        return false;
    }
    if (profileAdapterPhase("adapter.root.Region", [&]() { return writeIdbRegion(); }) != kDbSuccess) {
        return false;
    }
    if (profileAdapterPhase("adapter.root.Slot", [&]() { return writeIdbSlot(); }) != kDbSuccess) {
        return false;
    }
    if (profileAdapterPhase("adapter.root.Group", [&]() { return writeIdbGroup(); }) != kDbSuccess) {
        return false;
    }
    if (profileAdapterPhase("adapter.root.Fill", [&]() { return writeIdbFill(); }) != kDbSuccess) {
        return false;
    }
    if (profileAdapterPhase("adapter.root.SpecialNet", [&]() { return writeIdbSpecialNet(); }) != kDbSuccess) {
        return false;
    }
    if (profileAdapterPhase("adapter.root.Net", [&]() { return writeIdbNet(); }) != kDbSuccess) {
        return false;
    }

    return true;
} // writeChip2Edadb


bool DefWriteEdadb::writeDbSynthesis2Edadb() {
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeDbSynthesis2Edadb Design enabled"
              << std::endl;
    if (writeIdbDesign() != kDbSuccess) {
        return false;
    }

    return true;
} // writeDbSynthesis2Edadb


bool DefWriteEdadb::writeLef2Edadb() {
    return true;
}





int32_t DefWriteEdadb::writeIdbDesign() {
    IdbDesign* design = _def_service->get_design();
    if (design == nullptr) {
        std::cerr << "writeIdbDesign failed: design is nullptr" << std::endl;
        return kDbFail;
    }

    if (design->get_version().empty()) {
        design->set_version("5.8");
    }

    IdbUnits* def_units = design->get_units();
    IdbUnits* lef_units = design->get_layout() == nullptr ? nullptr : design->get_layout()->get_units();
    if (def_units == nullptr && lef_units == nullptr) {
        std::cout << "Write UNITS error..." << std::endl;
        return kDbFail;
    }

    int32_t micron_dbu = def_units->get_micron_dbu() > 0
                              ? def_units->get_micron_dbu()
                              : lef_units->get_micron_dbu();
    if (micron_dbu <= 0) {
        std::cout << "Write UNITS error..." << std::endl;
        return kDbFail;
    }
    if (def_units->get_micron_dbu() <= 0) {
        def_units->set_microns_dbu(micron_dbu);
    }

    if (design->get_bus_bit_chars() == nullptr) {
        std::cout << "Write BUSBITCHARS error..." << std::endl;
        return kDbFail;
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbDesign insert name="
              << design->get_design_name()
              << " version=" << design->get_version()
              << " micron_dbu=" << micron_dbu << std::endl;

    if (!edadb::insertObject<idb::IdbDesign>(design, false)) {
        std::cerr << "DefWriteEdadb::writeIdbDesign failed to insertObject" << std::endl;
        return kDbFail;
    }

    return kDbSuccess;
}

int32_t DefWriteEdadb::writeIdbDie(void) {
    IdbLayout* layout = _def_service->get_layout();
    IdbDie* die = layout->get_die();
    if (die == nullptr) {
       std::cout << "Write DIE error..." << std::endl;
       return kDbFail;
    }

    edadb::Shadow<idb::IdbDie> die_sd;
    if (!die_sd.toShadow(die)) {
        std::cerr << "DefWriteEdadb::writeIdbDie failed to convert shadow" << std::endl;
        return kDbFail;
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbDie insert point_count="
              << die->get_points().size() << std::endl;

    if (!edadb::insertObject<edadb::Shadow<idb::IdbDie>>(&die_sd, false)) {
        std::cerr << "DefWriteEdadb::writeIdbDie failed to insertObject" << std::endl;
        return kDbFail;
    }

    return kDbSuccess;
}

int32_t DefWriteEdadb::writeIdbRow(void) {
    IdbLayout* layout = _def_service->get_layout();
    IdbRows* rows = layout->get_rows();
    if (rows == nullptr) {
      std::cout << "Write ROWS error..." << std::endl;
      return kDbFail;
    }

    vector<IdbRow*>& row_vec = rows->get_row_list();
    vector<edadb::Shadow<idb::IdbRow>> row_sd_vec;
    row_sd_vec.reserve(row_vec.size());
    for (uint32_t row_idx = 0; row_idx < row_vec.size(); ++row_idx) {
        row_sd_vec.emplace_back();
        if (!row_sd_vec.back().toShadow(row_vec[row_idx], &row_idx)) {
            std::cerr << "DefWriteEdadb::writeIdbRow failed to convert row shadow" << std::endl;
            return kDbFail;
        }
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbRow insert row_count="
              << row_sd_vec.size() << std::endl;

    if (!edadb::insertVector<edadb::Shadow<idb::IdbRow>>(row_sd_vec, false)) {
        std::cerr << "DefWriteEdadb::writeIdbRow failed to insertVector" << std::endl;
        return kDbFail;
    }

    return kDbSuccess;
}

int32_t DefWriteEdadb::writeIdbTrackGrid(void) {
    IdbLayout* layout = _def_service->get_layout();
    IdbTrackGridList* track_grid_list = layout->get_track_grid_list();
    if (track_grid_list == nullptr) {
        std::cout << "Write Track Grid error..." << std::endl;
        return kDbFail;
    }

    vector<edadb::Shadow<idb::IdbTrackGrid>> track_grid_sd_vec;
    vector<IdbTrackGrid*>& track_grid_vec = track_grid_list->get_track_grid_list();
    track_grid_sd_vec.reserve(track_grid_vec.size());
    for (auto* track_grid : track_grid_vec) {
        track_grid_sd_vec.emplace_back();
        if (!track_grid_sd_vec.back().toShadow(track_grid)) {
            std::cerr << "DefWriteEdadb::writeIdbTrackGrid failed to convert track grid shadow" << std::endl;
            return kDbFail;
        }
    }

    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbTrackGrid insert track_grid_count="
              << track_grid_sd_vec.size() << std::endl;

    if (!edadb::insertVector<edadb::Shadow<idb::IdbTrackGrid>>(track_grid_sd_vec, false)) {
        std::cerr << "DefWriteEdadb::writeIdbTrackGrid failed to insertVector" << std::endl;
        return kDbFail;
    }

    return kDbSuccess;
}

int32_t DefWriteEdadb::writeIdbGCellGrid(void) {
    IdbLayout* layout = _def_service->get_layout();  // Lef
    IdbGCellGridList* gcell_grid_list = layout->get_gcell_grid_list();
    if (gcell_grid_list == nullptr) {
        std::cout << "Write GCELLGRID error..." << std::endl;
        return kDbFail;
    }

    vector<IdbGCellGrid*>& gcell_grid_vec = gcell_grid_list->get_gcell_grid_list();
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbGCellGrid insert gcell_grid_count="
              << gcell_grid_vec.size() << std::endl;

    if (gcell_grid_vec.empty()) {
        return kDbSuccess;
    }

    if (!edadb::insertVector<idb::IdbGCellGrid>(gcell_grid_vec, false)) {
        std::cerr << "DefWriteEdadb::writeIdbGCellGrid failed to insertVector" << std::endl;
        return kDbFail;
    }

    return kDbSuccess;
}

int32_t DefWriteEdadb::writeIdbVia(void) {
    IdbDesign* design = _def_service->get_design();  // Def
    if (design == nullptr) {
        std::cerr << "writeIdbVia failed: design is nullptr" << std::endl;
        return kDbFail;
    }

    IdbVias* via_list = design->get_via_list();
    if (via_list == nullptr) {
      std::cout << "Write VIAS error" << std::endl;
      return kDbFail;
    }

    vector<IdbVia*>& via_vec = via_list->get_via_list();
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbVia insert via_count="
              << via_vec.size() << std::endl;

    if (via_vec.empty()) {
      return kDbSuccess;
    }

    if (!edadb::insertVector<idb::IdbVia>(via_vec, false)) {
        std::cerr << "DefWriteEdadb::writeIdbVia failed to insertVector" << std::endl;
        return kDbFail;
    }

    return kDbSuccess;
}

int32_t DefWriteEdadb::writeIdbInstance(void) {
    IdbDesign* design = _def_service->get_design();  // Def
    if (design == nullptr) {
        std::cerr << "writeIdbInstance failed: design is nullptr" << std::endl;
        return kDbFail;
    }

    IdbInstanceList* instance_list = design->get_instance_list();
    if (instance_list == nullptr) {
      std::cout << "Write COMPONENTS error..." << std::endl;
      return kDbFail;
    }

    vector<IdbInstance*>& inst_vec = instance_list->get_instance_list();
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbInstance insert instance_count="
              << inst_vec.size() << std::endl;

    if (inst_vec.empty()) {
      return kDbSuccess;
    }

    if (inst_vec.size() > std::numeric_limits<uint32_t>::max()) {
        std::cerr << "DefWriteEdadb::writeIdbInstance: instance count exceeds the supported index range" << std::endl;
        return kDbFail;
    }
#ifdef EDADB_BACKEND_DUCKDB
    constexpr size_t window_size = 512;
#else
    constexpr size_t window_size = 128;
#endif
    for (size_t first = 0; first < inst_vec.size();) {
        const auto count = std::min(window_size, inst_vec.size() - first);
        std::vector<edadb::Shadow<idb::IdbInstance>> shadows(count);
        for (size_t offset = 0; offset < count; ++offset) {
            const auto index = static_cast<uint32_t>(first + offset);
            if (!shadows[offset].toShadow(inst_vec[index], &index)) {
                std::cerr << "DefWriteEdadb::writeIdbInstance failed to convert instance shadow" << std::endl;
                return kDbFail;
            }
        }
        if (!edadb::insertVector(shadows, false)) {
            std::cerr << "DefWriteEdadb::writeIdbInstance failed to insert instance window" << std::endl;
            return kDbFail;
        }
        first += count;
    }

    return kDbSuccess;
}

int32_t DefWriteEdadb::writeIdbPin(void) {
    IdbDesign* design = _def_service->get_design();
    if (design == nullptr) {
        std::cerr << "writeIdbPin failed: design is nullptr" << std::endl;
        return kDbFail;
    }

    IdbPins* pin_list = design->get_io_pin_list();
    if (pin_list == nullptr) {
      std::cout << "Write PINS error..." << std::endl;
      return kDbFail;
    }

    vector<IdbPin*>& pin_vec = pin_list->get_pin_list();
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbPin insert pin_count="
              << pin_vec.size() << std::endl;

    if (pin_vec.empty()) {
      return kDbSuccess;
    }

    if (pin_vec.size() > std::numeric_limits<uint32_t>::max()) return kDbFail;
    const bool written = edadb::insertGenerated<edadb::Shadow<idb::IdbPin>>(pin_vec.size(),
        [&](size_t index, auto& pin_sd) {
            const auto pin_idx = static_cast<uint32_t>(index);
            if (pin_sd.toShadow(pin_vec[index], &pin_idx)) return true;
            std::cerr << "DefWriteEdadb::writeIdbPin failed to convert pin shadow" << std::endl;
            return false;
        }, false);
    return written ? kDbSuccess : kDbFail;
}

int32_t DefWriteEdadb::writeIdbBlockage(void) {
    IdbDesign* design = _def_service->get_design();
    if (design == nullptr) {
        std::cerr << "writeIdbBlockage failed: design is nullptr" << std::endl;
        return kDbFail;
    }

    IdbBlockageList* blockage_list = design->get_blockage_list();
    if (blockage_list == nullptr) {
      std::cout << "Write BLOCKAGES error..." << std::endl;
      return kDbFail;
    }

    vector<IdbBlockage*> blockage_vec = blockage_list->get_blockage_list();
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbBlockage insert blockage_count="
              << blockage_vec.size() << std::endl;

    if (blockage_vec.empty()) {
      return kDbSuccess;
    }

    vector<edadb::Shadow<idb::IdbBlockage>*> blockage_sd_vec;
    blockage_sd_vec.reserve(blockage_vec.size());
    for (auto& blockage : blockage_vec) {
        auto* blockage_sd = new edadb::Shadow<idb::IdbBlockage>();
        if (!blockage_sd->toShadow(blockage)) {
            delete blockage_sd;
            for (auto* converted_blockage_sd : blockage_sd_vec) {
                delete converted_blockage_sd;
            }
            std::cerr << "DefWriteEdadb::writeIdbBlockage failed to convert blockage shadow" << std::endl;
            return kDbFail;
        }
        blockage_sd_vec.emplace_back(blockage_sd);
    }

    bool ok = edadb::insertVector<edadb::Shadow<idb::IdbBlockage>>(blockage_sd_vec, false);
    for (auto& blockage_sd : blockage_sd_vec) {
        delete blockage_sd;
        blockage_sd = nullptr;
    }

    if (!ok) {
        std::cerr << "DefWriteEdadb::writeIdbBlockage failed to insertVector" << std::endl;
        return kDbFail;
    }

    return kDbSuccess;
}

int32_t DefWriteEdadb::writeIdbRegion(void) {
    IdbDesign* design = _def_service->get_design();  // def
    if (design == nullptr) {
        std::cerr << "writeIdbRegion failed: design is nullptr" << std::endl;
        return kDbFail;
    }

    IdbRegionList* region_list = design->get_region_list();
    if (region_list == nullptr) {
      std::cout << "Write REGIONS error..." << std::endl;
      return kDbFail;
    }

    vector<IdbRegion*>& region_vec = region_list->get_region_list();
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbRegion insert region_count="
              << region_vec.size() << std::endl;

    if (region_vec.empty()) {
      return kDbSuccess;
    }

    if (!edadb::insertVector<idb::IdbRegion>(region_vec, false)) {
        std::cerr << "DefWriteEdadb::writeIdbRegion failed to insertVector" << std::endl;
        return kDbFail;
    }

    return kDbSuccess;
}

int32_t DefWriteEdadb::writeIdbSlot(void) {
    IdbDesign* design = _def_service->get_design();  // def
    if (design == nullptr) {
        std::cerr << "writeIdbSlot failed: design is nullptr" << std::endl;
        return kDbFail;
    }

    IdbSlotList* slot_list = design->get_slot_list();
    if (slot_list == nullptr) {
      std::cout << "Write SLOTS error..." << std::endl;
      return kDbFail;
    }

    vector<IdbSlot*>& slot_vec = slot_list->get_slot_list();
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbSlot insert slot_count="
              << slot_vec.size() << std::endl;

    if (slot_vec.empty()) {
      return kDbSuccess;
    }

    vector<edadb::Shadow<idb::IdbSlot>*> slot_sd_vec;
    slot_sd_vec.reserve(slot_vec.size());
    for (uint32_t slot_idx = 0; slot_idx < slot_vec.size(); ++slot_idx) {
        auto* slot_sd = new edadb::Shadow<idb::IdbSlot>();
        if (!slot_sd->toShadow(slot_vec[slot_idx], &slot_idx)) {
            delete slot_sd;
            for (auto* converted_slot_sd : slot_sd_vec) {
                delete converted_slot_sd;
            }
            std::cerr << "DefWriteEdadb::writeIdbSlot failed to convert slot shadow" << std::endl;
            return kDbFail;
        }
        slot_sd_vec.emplace_back(slot_sd);
    }

    bool ok = edadb::insertVector<edadb::Shadow<idb::IdbSlot>>(slot_sd_vec, false);
    for (auto& slot_sd : slot_sd_vec) {
        delete slot_sd;
        slot_sd = nullptr;
    }

    if (!ok) {
        std::cerr << "DefWriteEdadb::writeIdbSlot failed to insertVector" << std::endl;
        return kDbFail;
    }

    return kDbSuccess;
}

int32_t DefWriteEdadb::writeIdbGroup(void) {
    IdbDesign* design = _def_service->get_design();  // def
    if (design == nullptr) {
        std::cerr << "writeIdbGroup failed: design is nullptr" << std::endl;
        return kDbFail;
    }

    IdbGroupList* group_list = design->get_group_list();
    if (group_list == nullptr) {
      std::cout << "Write GROUPS error..." << std::endl;
      return kDbFail;
    }

    vector<IdbGroup*>& group_vec = group_list->get_group_list();
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbGroup insert group_count="
              << group_vec.size() << std::endl;

    if (group_vec.empty()) {
      return kDbSuccess;
    }

    vector<edadb::Shadow<idb::IdbGroup>*> group_sd_vec;
    group_sd_vec.reserve(group_vec.size());
    for (auto* group : group_vec) {
        auto* group_sd = new edadb::Shadow<idb::IdbGroup>();
        if (!group_sd->toShadow(group)) {
            delete group_sd;
            for (auto* converted_group_sd : group_sd_vec) {
                delete converted_group_sd;
            }
            std::cerr << "DefWriteEdadb::writeIdbGroup failed to convert group shadow" << std::endl;
            return kDbFail;
        }
        group_sd_vec.emplace_back(group_sd);
    }

    bool ok = edadb::insertVector<edadb::Shadow<idb::IdbGroup>>(group_sd_vec, false);
    for (auto& group_sd : group_sd_vec) {
        delete group_sd;
        group_sd = nullptr;
    }

    if (!ok) {
        std::cerr << "DefWriteEdadb::writeIdbGroup failed to insertVector" << std::endl;
        return kDbFail;
    }

    return kDbSuccess;
}

int32_t DefWriteEdadb::writeIdbFill(void) {
    IdbDesign* design = _def_service->get_design();  // def
    if (design == nullptr) {
        std::cerr << "writeIdbFill failed: design is nullptr" << std::endl;
        return kDbFail;
    }

    IdbFillList* fill_list = design->get_fill_list();
    if (fill_list == nullptr) {
      std::cout << "Write FILLS error..." << std::endl;
      return kDbFail;
    }

    vector<IdbFill*>& fill_vec = fill_list->get_fill_list();
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbFill insert fill_count="
              << fill_vec.size() << std::endl;

    if (fill_vec.empty()) {
      return kDbSuccess;
    }

    vector<edadb::Shadow<idb::IdbFill>*> fill_sd_vec;
    fill_sd_vec.reserve(fill_vec.size());
    for (auto& fill : fill_vec) {
        auto* fill_sd = new edadb::Shadow<idb::IdbFill>();
        if (!fill_sd->toShadow(fill)) {
            delete fill_sd;
            for (auto* converted_fill_sd : fill_sd_vec) {
                delete converted_fill_sd;
            }
            std::cerr << "DefWriteEdadb::writeIdbFill failed to convert fill shadow" << std::endl;
            return kDbFail;
        }
        fill_sd_vec.emplace_back(fill_sd);
    }

    bool ok = edadb::insertVector<edadb::Shadow<idb::IdbFill>>(fill_sd_vec, false);
    for (auto& fill_sd : fill_sd_vec) {
        delete fill_sd;
        fill_sd = nullptr;
    }

    if (!ok) {
        std::cerr << "DefWriteEdadb::writeIdbFill failed to insertVector" << std::endl;
        return kDbFail;
    }

    return kDbSuccess;
}

int32_t DefWriteEdadb::writeIdbSpecialNet(void) {
    IdbDesign* design = _def_service->get_design();  // def
    if (design == nullptr) {
        std::cerr << "writeIdbSpecialNet failed: design is nullptr" << std::endl;
        return kDbFail;
    }

    IdbSpecialNetList* special_net_list = design->get_special_net_list();
    if (special_net_list == nullptr) {
      std::cout << "Write SPECIALNETS error..." << std::endl;
      return kDbFail;
    }

    vector<idb::IdbSpecialNet*>& special_net_vec = special_net_list->get_net_list();
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbSpecialNet insert special_net_count="
              << special_net_vec.size() << " segment_count="
              << special_net_list->get_segment_num() << std::endl;

    if (special_net_vec.empty()) {
      return kDbSuccess;
    }

    // Keep one root Shadow alive; reuse SQL and the outer design transaction.
    auto insert_op = edadb::makeInsertOp<edadb::Shadow<idb::IdbSpecialNet>>();
    for (auto* special_net : special_net_vec) {
        edadb::Shadow<idb::IdbSpecialNet> special_net_sd;
        if (!special_net_sd.toShadow(special_net)) {
            std::cerr << "DefWriteEdadb::writeIdbSpecialNet failed to convert special-net shadow" << std::endl;
            return kDbFail;
        }
        if (insert_op.insert(&special_net_sd) < 0) {
            std::cerr << "DefWriteEdadb::writeIdbSpecialNet failed to insert shadow" << std::endl;
            return kDbFail;
        }
    }

    return kDbSuccess;
}

int32_t DefWriteEdadb::writeIdbNet(void) {
    IdbDesign* design = _def_service->get_design();  // def
    if (design == nullptr) {
        std::cerr << "writeIdbNet failed: design is nullptr" << std::endl;
        return kDbFail;
    }

    IdbNetList* net_list = design->get_net_list();
    if (net_list == nullptr) {
      std::cout << "Write NETS error..." << std::endl;
      return kDbFail;
    }

    vector<idb::IdbNet*>& net_vec = net_list->get_net_list();
    EDADB_IDB_DEBUG_STREAM << "[EDADB-IDB] writeIdbNet insert net_count="
              << net_vec.size() << " segment_count="
              << net_list->get_segment_num() << std::endl;

    if (net_vec.empty()) {
      return kDbSuccess;
    }

    if (net_vec.size() > std::numeric_limits<uint32_t>::max()) return kDbFail;
    // The index preserves Net delivery order. The batch hint controls buffering,
    // not identity or durability: writeDb2Edadb owns the transaction.
    const bool written = edadb::insertGenerated<edadb::Shadow<idb::IdbNet>>(net_vec.size(),
        [&](size_t index, auto& net_sd) {
            const auto net_idx = static_cast<uint32_t>(index);
            if (net_sd.toShadow(net_vec[index], &net_idx)) return true;
            std::cerr << "DefWriteEdadb::writeIdbNet failed to convert net shadow" << std::endl;
            return false;
        }, false, 512);
    if (!written) {
        std::cerr << "DefWriteEdadb::writeIdbNet failed to write net family" << std::endl;
        return kDbFail;
    }

    return kDbSuccess;
}


#undef EDADB_IDB_DEBUG_STREAM

}  // namespace idb
