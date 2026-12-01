#include "codec.hpp"
#include "write_probe.h"
#include <sqlite3.h>
#include <filesystem>
#include <sstream>
#include <array>

static const std::string rootName = "iNetSD";
static const std::string wireName = rootName+"__wire_list_sd_iRegWireSD";
static const std::string segmentName = wireName+"__segment_list_sd_iRegWireSegSD";
static const std::array<std::string,8> paths = {rootName,rootName+"__io_pin_name_list_sd___edadb_primitive_vector",
    rootName+"__instance_pin_list_sd_iNetPinRef",wireName,segmentName,segmentName+"__point_list_sd_iCoordSD",
    segmentName+"__via_ref_list_sd_iRegViaRef",segmentName+"__virtual_point_index_list_sd___edadb_primitive_vector"};

template<class Sink> static void rows(size_t path, const std::vector<Net>& nets, Sink&& row) {
    for (const auto& net : nets) {
        if (path==0) row(net.name,uint64_t(net.ord),net.original_name,uint8_t(net.connect_type),uint8_t(net.source_type),
                         net.weight,net.xtalk,net.fix_bump,net.frequency);
        if (path==1) for (size_t idx=0; idx<net.io_pin_names.size(); ++idx) row(uint32_t(idx),net.io_pin_names[idx],net.name);
        if (path==2) for (const auto& pin : net.instance_pin_refs) row(uint64_t(pin.ord),pin.instance_name,pin.pin_name,net.name);
        if (path<3) continue;
        for (const auto& wire : net.wires) {
            auto wid = uint64_t(wire.id);
            if (path==3) { row(wid,uint64_t(wire.vec_idx),uint8_t(wire.wire_state),wire.shield_name,net.name); continue; }
            for (const auto& seg : wire.segments) {
                auto sid = uint64_t(seg.id);
                if (path==4) {
                    auto emit = [&](auto... rect) { row(sid,uint64_t(seg.vec_idx),seg.layer_name,seg.is_via,seg.is_rect,
                                                        rect...,net.name,wid); };
                    if (auto& rect = seg.delta_rect) emit(uint64_t(rect->vec_idx),rect->xl,rect->yl,rect->xh,rect->yh);
                    else emit(nullptr,nullptr,nullptr,nullptr,nullptr);
                }
                if (path==5) for (const auto& point : seg.points) row(uint64_t(point.vec_idx),point.x,point.y,net.name,wid,sid);
                if (path==6) for (const auto& via : seg.via_refs) row(uint64_t(via.ord),via.via_name,uint64_t(via.point_index),net.name,wid,sid);
                if (path==7) for (size_t idx=0; idx<seg.virtual_point_indices.size(); ++idx)
                    row(uint32_t(idx),uint64_t(seg.virtual_point_indices[idx]),net.name,wid,sid);
            }
        }
    }
}

static std::string columnDDL(const std::string& schema) {
    std::ifstream input(schema);
    require(input.good(),"missing DDL: "+schema);
    std::ostringstream ddl;
    ddl << input.rdbuf();
    return ddl.str();
}

static void duckExec(Connection& connection,const std::string& sql) {
    auto result = connection.Query(sql);
    require(!result->HasError(), result->GetError());
}

static void setup(Connection& connection) { duckExec(connection,"SET threads=1"); }

template<class Emit>
static void chunks(Connection& connection, const std::string& table, Emit emit) {
    Appender appender(connection,table);
    DataChunk chunk;
    chunk.Initialize(Allocator::DefaultAllocator(),appender.GetActiveTypes());
    size_t used=0;
    auto flush = [&](){
        if (!used) return;
        chunk.SetCardinality(used);
        appender.AppendDataChunk(chunk);
        chunk.Reset();
        used=0;
    };
    emit([&](auto&& fill) {
        size_t column=0;
        auto cell = [&](const auto& value) {
            auto& vec = chunk.data.at(column++);
            if constexpr (std::is_same_v<std::remove_cvref_t<decltype(value)>,std::nullptr_t>)
                FlatVector::Validity(vec).SetInvalid(used);
            else put(vec,used,value);
        };
        fill(cell);
        require(column==chunk.ColumnCount(),"column count");
        if (++used==1024) flush();
    });
    flush();
    appender.Close();
}

static void sqliteExec(sqlite3* db,const std::string& sql) {
    if (sqlite3_exec(db,sql.c_str(),nullptr,nullptr,nullptr)!=SQLITE_OK) throw std::runtime_error(sqlite3_errmsg(db));
}

static void sqliteRows(sqlite3* db,size_t path,const std::vector<Net>& nets) {
    size_t remaining=0;
    rows(path,nets,[&](const auto&...){++remaining;});
    sqlite3_stmt* raw=nullptr;
    std::unique_ptr<sqlite3_stmt,decltype(&sqlite3_finalize)> stmt(nullptr,sqlite3_finalize);
    size_t inBatch=0, current=0, parameter=0;
    rows(path,nets,[&](const auto&... values){
        if (!inBatch) {
            auto batch=std::min<size_t>({remaining,64,size_t(sqlite3_limit(db,SQLITE_LIMIT_VARIABLE_NUMBER,-1))/sizeof...(values)});
            require(batch>0,"parameter limit");
            if (current!=batch) {
                std::string tuple="(";
                for (size_t col=0; col<sizeof...(values); ++col) tuple+=(col?",?":"?");
                tuple+=")";
                std::string sql="INSERT INTO "+paths[path]+" VALUES ";
                for (size_t idx=0; idx<batch; ++idx) sql+=(idx?",":"")+tuple;
                if (sqlite3_prepare_v2(db,sql.c_str(),-1,&raw,nullptr)!=SQLITE_OK) throw std::runtime_error(sqlite3_errmsg(db));
                stmt.reset(raw);
                current=batch;
            }
            parameter=0;
        }
        auto bind=[&](const auto& value) {
            using Cell=std::remove_cvref_t<decltype(value)>;
            int rc;
            ++parameter;
            if constexpr (std::is_same_v<Cell,std::nullptr_t>) rc=sqlite3_bind_null(raw,parameter);
            else if constexpr (std::is_same_v<Cell,std::string>) rc=sqlite3_bind_text(raw,parameter,value.data(),value.size(),SQLITE_TRANSIENT);
            else if constexpr (std::is_floating_point_v<Cell>) rc=sqlite3_bind_double(raw,parameter,value);
            else rc=sqlite3_bind_int64(raw,parameter,value);
            if (rc!=SQLITE_OK) throw std::runtime_error(sqlite3_errmsg(db));
        };
        (bind(values),...);
        --remaining;
        if (++inBatch==current) {
            if (sqlite3_step(raw)!=SQLITE_DONE || sqlite3_reset(raw)!=SQLITE_OK) throw std::runtime_error(sqlite3_errmsg(db));
            inBatch=0;
        }
    });
}

void createNested(Connection& connection) {
    Net example;
    std::string ddl="CREATE TABLE Net(";
    fields(example,[&](auto field,auto& value){
        if (std::string_view(field)!="id") ddl+=std::string(field)+" "+type<std::remove_cvref_t<decltype(value)>>().ToString()+",";
    });
    duckExec(connection,ddl+"PRIMARY KEY(name))");
}

void appendNested(Connection& connection,const std::vector<Net>& nets) {
    chunks(connection,"Net",[&](auto next) {
        for (const auto& net:nets) next([&](auto cell){
            fields(net,[&](auto field,const auto& value){if (std::string_view(field)!="id") cell(value);});
        });
    });
    if (std::getenv("NET_WRITE_FAIL_AFTER_APPEND")) throw std::runtime_error("injected after appender close");
}

void store(const std::string& route,const std::string& file,const std::string& ddlFile,const std::vector<Net>& nets) {
    WriteProbe probe;
    if (route=="sqlite") {
        sqlite3* raw=nullptr;
        require(sqlite3_open(file.c_str(),&raw)==SQLITE_OK,"open");
        std::unique_ptr<sqlite3,decltype(&sqlite3_close)> database(raw,sqlite3_close);
        sqliteExec(raw,"PRAGMA foreign_keys=ON; PRAGMA journal_mode=DELETE; PRAGMA synchronous=FULL; BEGIN;");
        sqliteExec(raw,columnDDL(ddlFile));
        sqliteExec(raw,"COMMIT; BEGIN");
        for (size_t path=0;path<paths.size();++path) sqliteRows(raw,path,nets);
        sqliteExec(raw,"COMMIT");
        return;
    }
    {
    DuckDB database(file);
    Connection connection(database);
    setup(connection);
    probe.mark("open_config");
    duckExec(connection,"BEGIN");
    if (route=="nested" || route=="nested-single") {
        createNested(connection);
        probe.mark("begin_ddl");
        if (route=="nested") duckExec(connection,"COMMIT; BEGIN");
        probe.mark("schema_commit_data_begin");
        appendNested(connection,nets);
    } else {
        require(route=="duckdb","invalid engine");
        duckExec(connection,columnDDL(ddlFile));
        duckExec(connection,"COMMIT; BEGIN");
        for (size_t path=0;path<paths.size();++path) chunks(connection,paths[path],[&](auto next) {
            rows(path,nets,[&](const auto&... values){next([&](auto cell){(cell(values),...);});});
        });
    }
    probe.mark("encode_append_close");
    duckExec(connection,"COMMIT");
    probe.mark("data_commit");
    }
    probe.mark("database_close");
}

std::vector<Net> loadNested(Connection& connection) {
    auto result=connection.Query("SELECT * FROM Net ORDER BY ord");
    require(!result->HasError(),result->GetError());
    std::vector<Net> nets;
    while (auto chunk=result->Fetch()) {
        chunk->Flatten();
        for (idx_t row=0;row<chunk->size();++row) {
            auto& net=nets.emplace_back();
            size_t col=0;
            fields(net,[&](auto name,auto& value){if (std::string_view(name)!="id") get(chunk->data.at(col++),row,value);});
        }
    }
    return nets;
}

std::vector<Net> loadNested(const std::string& file) {
    require(std::filesystem::is_regular_file(file),"missing DB");
    DuckDB database(file);
    Connection connection(database);
    setup(connection);
    return loadNested(connection);
}
