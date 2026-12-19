#include "builder.h"
#include "edadb_idb_init.h"
#include "edadb_idb_schema.h"

#include <algorithm>
#include <chrono>
#include <iostream>
#include <memory>
#include <vector>

int main(int argc, char** argv) {
    if (argc != 5) return 2;
    const std::string mode = argv[4];
    if (mode != "direct" && mode != "cache") return 2;
    idb::IdbBuilder builder;
    std::vector<std::string> tech{argv[2]};
    using Helper = idb::edadb_adapter::EdadbIdbHelper;
    if (!builder.buildLef(tech, true) || !Helper::setIdbDefService(builder.buildDef(argv[3]))) return 1;
    if (idb::edadb_adapter::initReadDb(argv[1]) < 0) return 1;
    using Net = edadb::Shadow<idb::IdbNet>;
    std::vector<std::unique_ptr<Net>> nets;
    {
        auto reader = edadb::makeReadAllOp<Net>(edadb::ReadMode::OrderedCursor);
        while (true) {
            auto net = std::make_unique<Net>();
            const int status = edadb::readNext(reader, net.get());
            if (status < 0) return 1;
            if (status == 0) break;
            nets.emplace_back(std::move(net));
        }
    }
    if (!edadb::closeDatabase()) return 1;
    std::stable_sort(nets.begin(), nets.end(), [](const auto& left, const auto& right) {
        return left->_order_sd < right->_order_sd;
    });
    std::vector<std::unique_ptr<idb::IdbRegularWire>> wires;
    const auto start = std::chrono::steady_clock::now();
    idb::edadb_adapter::NetReferences references;
    for (const auto& net : nets) {
        for (auto* shadow : net->_wire_list_sd) {
            auto wire = std::make_unique<idb::IdbRegularWire>();
            if (!shadow->restore(wire.get(), true, nullptr, mode == "cache" ? &references : nullptr)) return 1;
            wires.emplace_back(std::move(wire));
        }
    }
    const auto elapsed = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start);
    std::size_t segments = 0, points = 0, vias = 0;
    for (const auto& wire : wires) {
        for (auto* segment : wire->get_segment_list()) {
            if (!segment->get_layer() || segment->get_layer() != Helper::findIdbLayerByName(segment->get_layer_name())) return 1;
            ++segments;
            points += segment->get_point_list().size();
            for (auto* via : segment->get_via_list()) {
                auto* original = Helper::findIdbViaByName(via->get_name());
                if (!original || original == via || original->get_instance() != via->get_instance()) return 1;
                ++vias;
            }
        }
    }
    std::cout << "WIRE_READ\tordered\t" << elapsed.count() << '\t' << nets.size() << '\t' << wires.size()
              << '\t' << segments << '\t' << points << '\t' << vias << '\n';
}
