#include "edadb_idb_init.h"
#include "edadb_idb_schema.h"

#include <chrono>
#include <iostream>
#include <string_view>

int main(int argc, char** argv)
{
    if (argc != 3) return 2;
    const std::string_view mode = argv[2];
    if (mode != "lookup" && mode != "ordered") return 2;
    if (idb::edadb_adapter::initReadDb(argv[1]) < 0) return 1;

    using Net = edadb::Shadow<idb::IdbNet>;
    using Clock = std::chrono::steady_clock;
    std::size_t roots = 0, wires = 0, segments = 0;
    const auto start = Clock::now();
    {
        auto reader = edadb::makeReadAllOp<Net>(mode == "lookup" ? edadb::ReadMode::Lookup : edadb::ReadMode::OrderedCursor);
        while (true) {
            Net root;
            const int status = edadb::readNext(reader, &root);
            if (status < 0) return 1;
            if (status == 0) break;
            ++roots;
            wires += root._wire_list_sd.size();
            segments += root.getSegmentCount();
        }
    }
    const auto elapsed = std::chrono::duration<double, std::milli>(Clock::now() - start).count();
    if (!edadb::closeDatabase()) return 1;
    std::cout << "NET_READ\t" << mode << '\t' << elapsed << '\t' << roots << '\t' << wires << '\t' << segments << '\n';
}
