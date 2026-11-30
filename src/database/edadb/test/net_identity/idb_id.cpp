#include "IdbNet.h"
#include <iostream>

int main()
{
    idb::IdbNetList original;
    auto old_id = original.add_net("Z")->get_id();
    original.add_net("A");
    idb::IdbNetList restored;
    restored.add_net("A");
    auto new_id = restored.add_net("Z")->get_id();
    auto* by_old_id = restored.find_net(old_id);
    if (!by_old_id || old_id == new_id || by_old_id->get_net_name() != "A") return 1;
    std::cout << "Z: " << old_id << " -> " << new_id << "; old ID now resolves to A\n";
}
