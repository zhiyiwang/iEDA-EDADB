#include "edadb.h"
#include <iostream>
#include <limits>
#include <stdexcept>

#define CHECK(expr) do { if (!(expr)) throw std::runtime_error(#expr); } while (false)

using duckdb::DataChunk;
using duckdb::idx_t;
using duckdb::Value;
static size_t calls;
extern "C" Value original(const DataChunk*, idx_t, idx_t) asm("__real__ZNK6duckdb9DataChunk8GetValueEmm");
extern "C" Value counted(const DataChunk*, idx_t, idx_t) asm("__wrap__ZNK6duckdb9DataChunk8GetValueEmm");
extern "C" Value counted(const DataChunk* chunk, idx_t column, idx_t row) {
    ++calls;
    return original(chunk, column, row);
}

enum class State : uint8_t { Initial = 1, Last = 255 };
struct Sample {
    int key = 0;
    int8_t small = 0;
    uint64_t large = 0;
    float fraction = 0;
    long double wide = 0;
    bool flag = false;
    State state = State::Initial;
    State* optional = nullptr;
    std::string text;
    std::string* label = nullptr;
    ~Sample() { delete optional; delete label; }
};
TABLE4CLASS(Sample, "sample", (key, small, large, fraction, wide, flag, state, optional, text, label));

static void rows(bool once) {
    auto query = edadb::makeGenericQueryOp<Sample>();
    CHECK(query.prepareRawSql(
        "SELECT id,-128,18446744073709551615::UBIGINT,0.5,-0.25,true,"
        "CASE WHEN id=1 THEN 255 END, CASE WHEN id<>2 THEN 255 END,"
        "CASE WHEN id=1 THEN concat('A',chr(0),'B') WHEN id=3 THEN '' END,"
        "CASE WHEN id=1 THEN repeat('z',72) WHEN id=3 THEN '' END FROM range(1,4) r(id) ORDER BY id") == 0);
    Sample sample;
    const std::string embedded("A\0B", 3);
    calls = 0;
    CHECK(query.readNext(&sample) == 1 && sample.key == 1 && sample.small == -128);
    CHECK(sample.large == std::numeric_limits<uint64_t>::max() && sample.fraction == 0.5f && sample.wide == -0.25L);
    CHECK(sample.flag && sample.state == State::Last && sample.optional && *sample.optional == State::Last);
    CHECK(sample.text == embedded && sample.label && *sample.label == std::string(72, 'z'));
    const auto saved = sample.text;
    CHECK(query.readNext(&sample) == 1 && sample.key == 2 && !sample.optional && !sample.label);
    CHECK(sample.text == embedded && sample.state == State::Last);
    CHECK(query.readNext(&sample) == 1 && sample.key == 3 && sample.label && sample.label->empty());
    CHECK(sample.optional && *sample.optional == State::Last && sample.text.empty());
    CHECK(query.readNext(&sample) == 0 && saved == embedded);
    CHECK(calls == (once ? 30u : 55u));
    std::cout << "mapped cells=30 null=5 GetValue=" << calls << '\n';
}

static void failures() {
    for (const auto& projection : {"1,128,1,0,0,false,1,1,'',''", "1,-129,1,0,0,false,1,1,'',''",
                                   "1,0,-1,0,0,false,1,1,'',''", "1,0,1,0,0,false,256,1,'',''",
                                   "1,0,1,0,0,false,-1,1,'',''", "1,0,1,0,0,false,'bad',1,'',''", "1"}) {
        Sample sample;
        sample.small = 33;
        sample.large = 99;
        auto query = edadb::makeGenericQueryOp<Sample>();
        CHECK(query.prepareRawSql(std::string("SELECT ") + projection) == 0);
        CHECK(query.readNext(&sample) < 0 && sample.state == State::Initial);
        if (std::string(projection).find("1,0,") != 0) CHECK(sample.small == 33);
        if (std::string(projection).find("1,0,-1") == 0) CHECK(sample.large == 99);
    }
    edadb::DbStatement query;
    CHECK(edadb::DbManager::i().initStatement(query) && query.prepare("SELECT ?::VARCHAR"));
    CHECK(query.fetchStep() == edadb::DbFetchStepResult::Row && query.fetchNull(0));
    std::string text = "retained";
    CHECK(!query.fetchColumn(0, &text) && text == "retained" && query.fetchStep() == edadb::DbFetchStepResult::Error);
    CHECK(query.resetForReuse() && query.bindColumn(1, "valid") && query.fetchStep() == edadb::DbFetchStepResult::Row);
    CHECK(query.fetchColumn(0, &text) && text == "valid" && query.fetchStep() == edadb::DbFetchStepResult::Done);
}

int main(int argc, char** argv) {
    CHECK(argc == 2 && (std::string(argv[1]) == "control" || std::string(argv[1]) == "candidate"));
    CHECK(edadb::initDatabase(":memory:"));
    rows(std::string(argv[1]) == "candidate");
    failures();
    CHECK(edadb::closeDatabase());
    std::cout << "PASS\n";
}
