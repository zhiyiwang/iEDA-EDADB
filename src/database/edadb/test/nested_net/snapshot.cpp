#include <type_traits>
#include "model.hpp"
#include "write_probe.h"
#include "builder.h"
#include "edadb_idb_schema.h"
#include "edadb_idb_init.h"
#include <chrono>
#include <filesystem>
#include <iostream>
#include <unistd.h>

using NetShadow = edadb::Shadow<idb::IdbNet>;
using WireShadow = edadb::Shadow<idb::IdbRegularWire>;
using SegmentShadow = edadb::Shadow<idb::IdbRegularWireSegment>;

void store(const std::string&, const std::string&, const std::string&, const std::vector<Net>&);
std::vector<Net> loadNested(const std::string&);

static void ensure(bool ok, const char* message) { if (!ok) throw std::runtime_error(message); }

static Net encode(NetShadow& root) {
    Net net;
    net.ord = root._order_sd;
    net.name = std::move(root._net_name_sd);
    net.original_name = std::move(root._original_net_name_sd);
    net.connect_type = int(root._connect_type_sd);
    net.source_type = int(root._source_type_sd);
    net.weight = root._weight_sd;
    net.xtalk = root._xtalk_sd;
    net.fix_bump = root._fix_bump_sd;
    net.frequency = root._frequency_sd;
    net.io_pin_names = std::move(root._io_pin_name_list_sd);
    for (auto& pin : root._instance_pin_list_sd)
        net.instance_pin_refs.push_back({I(pin._order_sd), std::move(pin.instance_name), std::move(pin.pin_name)});
    for (auto* ws : root._wire_list_sd) {
        auto& wire = net.wires.emplace_back();
        wire.id = ws->primary_key;
        wire.vec_idx = ws->_vec_idx;
        wire.wire_state = int(ws->_wire_state_sd);
        wire.shield_name = std::move(ws->_shield_name_sd);
        for (auto* ss : ws->_segment_list_sd) {
            auto& seg = wire.segments.emplace_back();
            seg.id = ss->primary_key;
            seg.vec_idx = ss->_vec_idx;
            seg.layer_name = std::move(ss->_layer_name_sd);
            seg.is_via = ss->_is_via_sd;
            seg.is_rect = ss->_is_rect_sd;
            if (auto* rect = ss->_delta_rect_sd)
                seg.delta_rect = Rect{0,rect->get_low_x(),rect->get_low_y(),rect->get_high_x(),rect->get_high_y()};
            for (auto& via : ss->_via_ref_list_sd)
                seg.via_refs.push_back({I(via._order_sd),std::move(via._via_name_sd),I(via._point_index_sd)});
            seg.virtual_point_indices.assign(ss->_virtual_point_index_list_sd.begin(),ss->_virtual_point_index_list_sd.end());
            for (auto* point : ss->_point_list_sd)
                seg.points.push_back({I(seg.points.size()),point->get_x(),point->get_y()});
        }
    }
    return net;
}

static void decode(Net& net, NetShadow& root) {
    root._order_sd = net.ord;
    root._net_name_sd = std::move(net.name);
    root._original_net_name_sd = std::move(net.original_name);
    root._connect_type_sd = idb::IdbConnectType(net.connect_type);
    root._source_type_sd = idb::IdbInstanceType(net.source_type);
    root._weight_sd = net.weight;
    root._xtalk_sd = net.xtalk;
    root._fix_bump_sd = net.fix_bump;
    root._frequency_sd = net.frequency;
    root._io_pin_name_list_sd = std::move(net.io_pin_names);
    for (auto& pin : net.instance_pin_refs)
        root._instance_pin_list_sd.push_back({uint64_t(pin.ord),std::move(pin.instance_name),std::move(pin.pin_name)});
    for (auto& wire : net.wires) {
        auto* ws = root._wire_list_sd.emplace_back(new WireShadow);
        ws->primary_key = wire.id;
        ws->_vec_idx = wire.vec_idx;
        ws->_wire_state_sd = idb::IdbWiringStatement(wire.wire_state);
        ws->_shield_name_sd = std::move(wire.shield_name);
        for (auto& seg : wire.segments) {
            auto* ss = ws->_segment_list_sd.emplace_back(new SegmentShadow);
            ss->primary_key = seg.id;
            ss->_vec_idx = seg.vec_idx;
            ss->_layer_name_sd = std::move(seg.layer_name);
            ss->_is_via_sd = seg.is_via;
            ss->_is_rect_sd = seg.is_rect;
            if (auto& rect = seg.delta_rect)
                ss->_delta_rect_sd = new idb::IdbRect(rect->xl,rect->yl,rect->xh,rect->yh);
            for (auto& via : seg.via_refs)
                ss->_via_ref_list_sd.push_back({uint64_t(via.ord),std::move(via.via_name),uint64_t(via.point_index)});
            ss->_virtual_point_index_list_sd.assign(seg.virtual_point_indices.begin(), seg.virtual_point_indices.end());
            for (auto& point : seg.points) {
                ensure(point.vec_idx == I(ss->_point_list_sd.size()), "invalid point order");
                ss->_point_list_sd.push_back(new idb::IdbCoordinate<int32_t>(point.x,point.y));
            }
        }
    }
}

static std::vector<Net> encodeRoots(idb::IdbNetList* roots) {
    std::vector<Net> nets;
    for (auto* obj : roots->get_net_list()) {
        uint32_t order = nets.size();
        NetShadow shadow;
        ensure(shadow.toShadow(obj,&order), "toShadow");
        nets.push_back(encode(shadow));
    }
    return nets;
}

#ifdef NET_COMMAND_HOOK
void createNested(duckdb::Connection&);
void appendNested(duckdb::Connection&,const std::vector<Net>&);
std::vector<Net> loadNested(duckdb::Connection&);

static std::shared_ptr<duckdb::Connection> activeConnection() {
    edadb::DbStatement statement;
    ensure(edadb::DbManager::i().initStatement(statement),"no active design connection");
    auto connection = statement.db.lock();
    ensure(bool(connection),"expired design connection");
    return connection;
}

bool writeNestedNetCommand(idb::IdbNetList* roots) try {
    auto connection=activeConnection();
    createNested(*connection);
    appendNested(*connection,encodeRoots(roots));
    return true;
} catch (const std::exception& error) { std::cerr << error.what() << '\n'; return false; }

bool readNestedNetCommand(const std::function<bool(NetShadow&)>& deliver) try {
    auto connection=activeConnection();
    auto nets=loadNested(*connection);
    for (auto& net : nets) {
        NetShadow shadow;
        decode(net,shadow);
        if (!deliver(shadow)) return false;
    }
    return true;
} catch (const std::exception& error) { std::cerr << error.what() << '\n'; return false; }
#else
int main(int argc, char** argv) try {
    if (argc < 10) return 2;
    std::string mode(argv[1]), route(argv[2]), file(argv[3]);
    idb::IdbBuilder builder;
    std::vector<std::string> tech{argv[7]}, cells(argv+8,argv+argc);
    ensure(builder.buildLef(tech,true) && builder.buildLef(cells), "LEF");
    auto* service = builder.buildDef(argv[4]);
    ensure(service && idb::edadb_adapter::EdadbIdbHelper::setIdbDefService(service), "DEF");
    auto* design = service->get_design();
    auto* roots = design->get_net_list();
    if (mode == "read") {
        for (auto* placeholder : roots->get_net_list())
            ensure(placeholder && placeholder->get_wire_list()->get_wire_list().empty(),"dependency DEF already contains routing");
        roots->reset();
    }
    if (const char* fd = std::getenv("NET_BENCH_READY_FD")) {
        char token = 'R';
        ensure(::write(std::stoi(fd), &token, 1) == 1 && ::read(0, &token, 1) == 1 && token=='G',"timing barrier");
    }
    using Clock = std::chrono::steady_clock;
    auto start = Clock::now();
    if (mode == "write") {
        WriteProbe probe;
        ensure(!std::filesystem::exists(file), "refusing to overwrite DB");
        auto nets=encodeRoots(roots);
        probe.mark("idb_to_buffer");
        store(route,file,argv[6],nets);
    } else if (mode == "read") {
        ensure(roots->get_net_list().empty(), "read control already contains nets");
        auto restore = [&](NetShadow& shadow) {
            ensure(shadow._order_sd == roots->get_net_list().size(),"invalid root order");
            auto* target = roots->add_net(shadow._net_name_sd);
            ensure(target && shadow.fromShadow(target), "fromShadow");
        };
        if (route == "nested" || route == "nested-single") {
            auto nets = loadNested(file);
            for (auto& net : nets) { NetShadow shadow; decode(net,shadow); restore(shadow); }
        } else {
            ensure(idb::edadb_adapter::initReadDb(file.c_str()) >= 0, "initReadDb");
            std::vector<std::unique_ptr<NetShadow>> pending;
            {
                auto reader = edadb::makeReadAllOp<NetShadow>(edadb::ReadMode::OrderedCursor);
                while (true) {
                    auto shadow = std::make_unique<NetShadow>();
                    int status = edadb::readNext(reader,shadow.get());
                    ensure(status >= 0, "ordered read");
                    if (!status) break;
                    pending.push_back(std::move(shadow));
                }
            }
            std::stable_sort(pending.begin(),pending.end(),[](const auto& left,const auto& right){
                return left->_order_sd < right->_order_sd;
            });
            for (auto& shadow : pending) { restore(*shadow); shadow.reset(); }
            ensure(edadb::closeDatabase(), "close");
        }
    } else if (mode != "native") return 2;
    double elapsed = std::chrono::duration<double,std::milli>(Clock::now()-start).count();
    if (mode != "write") {
        size_t links = 0, vias = 0, virtuals = 0;
        for (auto* net : roots->get_net_list()) {
            ensure(roots->find_net(net->get_id()) == net && roots->find_net(net->get_net_name()) == net,"net identity");
            for (auto* pin : net->get_io_pins()->get_pin_list()) {
                ensure(pin->get_net() && roots->find_net(pin->get_net()->get_net_name())==pin->get_net()
                       && design->get_io_pin_list()->find_pin(pin->get_pin_name()) == pin,"io backlink");
                std::cout << "BACKLINK\t" << net->get_net_name() << "\tPIN\t" << pin->get_pin_name()
                          << '\t' << pin->get_net()->get_net_name() << '\n';
                ++links;
            }
            for (auto* pin : net->get_instance_pin_list()->get_pin_list()) {
                auto* instance = design->get_instance_list()->find_instance(pin->get_instance()->get_name());
                ensure(pin->get_net() && roots->find_net(pin->get_net()->get_net_name())==pin->get_net()
                       && instance && instance->get_pin_by_term(pin->get_pin_name()) == pin,"instance backlink");
                std::cout << "BACKLINK\t" << net->get_net_name() << '\t' << instance->get_name() << '\t'
                          << pin->get_pin_name() << '\t' << pin->get_net()->get_net_name() << '\n';
                ++links;
            }
            for (auto* wire : net->get_wire_list()->get_wire_list())
                for (auto* seg : wire->get_segment_list()) {
                    for (auto* point : seg->get_point_list()) virtuals += seg->is_virtual(point);
                    for (auto* via : seg->get_via_list()) {
                        auto* ref = design->get_via_list()->find_via(via->get_name());
                        if (!ref) ref = service->get_layout()->get_via_list()->find_via(via->get_name());
                        ensure(ref && ref != via && ref->get_instance() == via->get_instance(),"via identity");
                        ++vias;
                    }
                }
        }
        std::cout << "GRAPH\t" << links << '\t' << vias << '\t' << virtuals << '\n';
        builder.saveDef(argv[5]);
    }
    std::cout << "SAMPLE\t" << mode << '\t' << route << '\t' << roots->get_net_list().size() << '\t' << elapsed << '\n';
    return 0;
} catch (const std::exception& error) { std::cerr << error.what() << '\n'; return 1; }
#endif
