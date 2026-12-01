#include "builder.h"
#include "def_builder/def_write_edadb.h"
#include "edadb_idb_schema.h"

#include <chrono>
#include <filesystem>
#include <iomanip>
#include <stdexcept>

using Clock = std::chrono::steady_clock;
using Instance = edadb::Shadow<idb::IdbInstance>;
using Net = edadb::Shadow<idb::IdbNet>;

static void require(bool ok, const char* operation)
{
    if (!ok) throw std::runtime_error(operation);
}

static void report(const char* stage, const char* family, Clock::time_point start)
{
    std::cout << "REF\t" << stage << '\t' << family << '\t' << std::fixed << std::setprecision(6)
              << std::chrono::duration<double, std::milli>(Clock::now() - start).count() << '\n';
}

class FamilyWriter : public idb::DefWriteEdadb {
public:
    using DefWriteEdadb::DefWriteEdadb;
    using DefWriteEdadb::writeIdbInstance;
    using DefWriteEdadb::writeIdbNet;
};

template<class Store>
static auto shadows(const char* name)
{
    std::vector<std::unique_ptr<Store>> rows;
    const auto start = Clock::now();
    {
        auto cursor = edadb::makeReadAllOp<Store>(edadb::ReadMode::OrderedCursor);
        while (true) {
            auto row = std::make_unique<Store>();
            const int status = edadb::readNext(cursor, row.get());
            require(status >= 0, "readNext");
            if (!status) break;
            rows.emplace_back(std::move(row));
        }
    }
    require(!rows.empty(), "no roots");
    report("shadow", name, start);
    return rows;
}

template<class Store>
static void replay(const std::vector<std::unique_ptr<Store>>& rows)
{
    std::vector<Store*> pointers;
    for (const auto& row : rows) pointers.emplace_back(row.get());
    require(edadb::insertVector<Store>(pointers, false), "Shadow audit write");
}

int main(int argc, char** argv)
{
    if (argc < 4 || std::filesystem::exists(argv[3])) return 2;
    if (std::string(argv[1]) == "shadow") {
        require(idb::edadb_adapter::initReadDb(argv[2]) >= 0, "read setup");
        auto instances = shadows<Instance>("Instance");
        auto nets = shadows<Net>("Net");
        require(edadb::closeDatabase(), "close source");
        require(idb::edadb_adapter::initWriteDb(argv[3], true) >= 0, "audit setup");
        replay(instances);
        replay(nets);
    } else if (std::string(argv[1]) == "write" && argc >= 6) {
        idb::IdbBuilder builder;
        std::vector<std::string> tech{argv[4]}, cells(argv + 5, argv + argc);
        require(builder.buildLef(tech, true) && builder.buildLef(cells), "LEF");
        auto* service = builder.buildDef(argv[2]);
        require(service && service->get_design(), "source DEF");
        FamilyWriter writer(service);
        require(idb::edadb_adapter::initWriteDb(argv[3], true) >= 0, "writer setup");
        auto start = Clock::now();
        require(writer.writeIdbInstance() == 0, "Instance writer");
        report("idb_write", "Instance", start);
        start = Clock::now();
        require(writer.writeIdbNet() == 0, "Net writer");
        report("idb_write", "Net", start);
    } else return 2;
    require(edadb::commitTransaction(), "commit");
    require(edadb::closeDatabase(), "close target");
}
