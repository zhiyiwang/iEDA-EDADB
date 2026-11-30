#include "builder.h"
#include "IdbGroup.h"
#include "IdbRegion.h"
#include "IdbSpecialNet.h"
#include <stdexcept>

static void check(bool ok) {
    if (!ok) throw std::runtime_error("iDB graph invariant failed");
}

int main(int argc, char** argv) {
    if (argc < 7) return 2;
    idb::IdbBuilder builder;
    std::vector<std::string> tech{argv[4]}, cells(argv + 5, argv + argc);
    check(builder.buildLef(tech, true) && builder.buildLef(cells));
    auto* service = std::string(argv[1]) == "native" ? builder.buildDef(argv[2])
                                                     : builder.buildDefFromEdadb(argv[1], argv[2]);
    check(service && service->get_design());
    auto* design = service->get_design();
    if (std::getenv("PATHS_MULTI_RECT")) {
        auto* pin = design->get_io_pin_list()->find_pin("clk");
        check(pin && pin->get_term() && !pin->get_term()->get_port_list().empty());
        auto* port = pin->get_term()->get_port_list().front();
        check(!port->get_layer_shape().empty());
        auto* shape = port->get_layer_shape().front();
        if (std::string(argv[1]) == "native") {
            check(shape->get_rect_list().size() == 1);
            shape->add_rect(-71, -72, 73, 74);
        }
        auto& rects = shape->get_rect_list();
        check(rects.size() == 2 && rects[0]->get_low_x() != -71 && rects[1]->get_low_x() == -71
              && rects[1]->get_low_y() == -72 && rects[1]->get_high_x() == 73 && rects[1]->get_high_y() == 74);
        if (const char* path = std::getenv("PATHS_SEED_DB")) check(builder.saveDefToEdadb(path));
    }
    auto* nets = design->get_net_list();
    auto* instances = design->get_instance_list();
    auto* layout = service->get_layout();
    for (auto* grid : layout->get_track_grid_list()->get_track_grid_list())
        for (auto* layer : grid->get_layer_list())
            check(layer && layout->get_layers()->find_layer(layer->get_name()) == layer);
    auto pins = [&](auto* net) {
        for (auto* pin : net->get_io_pins()->get_pin_list()) {
            check(pin && pin == design->get_io_pin_list()->find_pin(pin->get_pin_name()));
        }
        for (auto* pin : net->get_instance_pin_list()->get_pin_list()) {
            check(pin && pin->get_instance());
            auto* instance = instances->find_instance(pin->get_instance()->get_name());
            check(instance == pin->get_instance() && pin == instance->get_pin_by_term(pin->get_pin_name()));
        }
    };
    for (auto* net : nets->get_net_list()) {
        check(net && nets->find_net(net->get_id()) == net && nets->find_net(net->get_net_name()) == net);
        pins(net);
        for (auto* wire : net->get_wire_list()->get_wire_list()) {
            for (auto* segment : wire->get_segment_list()) {
                for (auto* point : segment->get_point_list())
                    if (segment->is_virtual(point))
                        std::cout << "VIRTUAL\t" << net->get_net_name() << '\t' << point->get_x() << '\t' << point->get_y() << '\n';
                for (auto* via : segment->get_via_list()) {
                    auto* definition = design->get_via_list()->find_via(via->get_name());
                    if (!definition) definition = layout->get_via_list()->find_via(via->get_name());
                    check(definition && definition != via && definition->get_instance() == via->get_instance());
                }
            }
        }
        for (auto* list : {net->get_io_pins(), net->get_instance_pin_list()}) {
            for (auto* pin : list->get_pin_list()) {
                check(pin->get_net());
                std::cout << "BACKLINK\t" << net->get_net_name() << '\t'
                          << (pin->get_instance() ? pin->get_instance()->get_name() : "PIN") << '\t'
                          << pin->get_pin_name() << '\t' << pin->get_net()->get_net_name() << '\n';
            }
        }
    }
    for (auto* net : design->get_special_net_list()->get_net_list()) pins(net);
    for (auto* group : design->get_group_list()->get_group_list()) {
        for (auto* instance : group->get_instance_list()->get_instance_list())
            check(instance == instances->find_instance(instance->get_name()));
        if (auto* region = group->get_region())
            check(region == design->get_region_list()->find_region(region->get_name()));
    }
    builder.saveDef(argv[3]);
    std::cout << "GRAPH PASS\n";
}
