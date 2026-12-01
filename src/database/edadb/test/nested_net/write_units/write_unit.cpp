#include "../store.cpp"
#include <chrono>
#include <iostream>
#include <map>

using Clock = std::chrono::steady_clock;

struct Times {
    Clock::time_point previous;
    std::map<std::string,double> values;
    void restart() { previous=Clock::now(); }
    void mark(const std::string& phase) {
        auto now=Clock::now();
        values[phase]=std::chrono::duration<double,std::milli>(now-previous).count();
        restart();
    }
    void report() const {
        double sum=0;
        for (const auto& [phase,ms]:values) {
            std::cout<<"TIME\t"<<phase<<'\t'<<ms<<'\n';
            sum+=ms;
        }
        std::cout<<"TIME\ttotal\t"<<sum<<'\n';
    }
};

static int64_t scalarInteger(sqlite3* database,const std::string& sql) {
    sqlite3_stmt* raw=nullptr;
    require(sqlite3_prepare_v2(database,sql.c_str(),-1,&raw,nullptr)==SQLITE_OK,sql);
    std::unique_ptr<sqlite3_stmt,decltype(&sqlite3_finalize)> stmt(raw,sqlite3_finalize);
    require(sqlite3_step(raw)==SQLITE_ROW,sql);
    return sqlite3_column_int64(raw,0);
}

static void verifySqlite(sqlite3* database,const std::vector<Net>& nets) {
    for (size_t path=0;path<paths.size();++path) {
        int64_t count=0;
        rows(path,nets,[&](const auto&...){++count;});
        require(scalarInteger(database,"SELECT count(*) FROM "+paths[path])==count,paths[path]);
    }
    require(!scalarInteger(database,"SELECT count(*) FROM pragma_foreign_key_check"),"FK mismatch");
}

static void sqliteUnit(const std::string& route,const std::string& file,const std::string& ddl,
                       const std::vector<Net>& nets,Times& timer) {
    sqlite3* db=nullptr;
    timer.restart();
    require(sqlite3_open(file.c_str(),&db)==SQLITE_OK,"sqlite open");
    sqliteExec(db,"PRAGMA foreign_keys=ON; PRAGMA journal_mode=DELETE; PRAGMA synchronous=FULL");
    timer.mark("open_config");
    sqliteExec(db,"BEGIN");
    sqliteExec(db,ddl);
    timer.mark("ddl");
    if (route=="sqlite") sqliteExec(db,"COMMIT; BEGIN");
    timer.mark("mid_commit_begin");
    for (size_t path=0;path<paths.size();++path) sqliteRows(db,path,nets);
    timer.mark("encode_execute");
    sqliteExec(db,"COMMIT");
    timer.mark("final_commit");
    if (file==":memory:") verifySqlite(db,nets);
    timer.restart();
    require(sqlite3_close(db)==SQLITE_OK,"sqlite close");
    timer.mark("close");
    if (file!=":memory:") {
        require(sqlite3_open_v2(file.c_str(),&db,SQLITE_OPEN_READONLY,nullptr)==SQLITE_OK,"reopen");
        verifySqlite(db,nets);
        require(sqlite3_close(db)==SQLITE_OK,"reclose");
    }
}

static void nestedUnit(const std::string& route,const std::string& file,const std::vector<Net>& nets,Times& timer) {
    timer.restart();
    {
        std::optional<DBConfig> config;
        if (route=="nested-preopen") config.emplace().options.maximum_threads=1;
        DuckDB db(file,config?&*config:nullptr);
        Connection conn(db);
        setup(conn);
        timer.mark("open_config");
        duckExec(conn,"BEGIN");
        createNested(conn);
        timer.mark("ddl");
        timer.mark("mid_commit_begin");
        appendNested(conn,nets);
        timer.mark("encode_execute");
        duckExec(conn,"COMMIT");
        timer.mark("final_commit");
        duckExec(conn,"SELECT CASE WHEN current_setting('threads')=1 THEN 1 ELSE error('threads') END");
        if (file==":memory:") require(loadNested(conn)==nets,"memory nested content");
        timer.restart();
    }
    timer.mark("close");
    if (file!=":memory:") require(loadNested(file)==nets,"reopened nested content");
}

static void instanceUnit(const std::string& route,const std::string& file,const std::string& seed,Times& timer) {
    DuckDB original(seed);
    Connection source(original);
    setup(source);
    auto schema=source.Query("SELECT sql FROM duckdb_tables() WHERE table_name='iInstSD'");
    require(!schema->HasError() && schema->RowCount()==1,"Instance schema");
    std::string ddl=schema->GetValue(0,0).ToString();
    auto data=source.Query("SELECT * FROM iInstSD ORDER BY _order_sd");
    require(!data->HasError() && data->RowCount()==2604,"Instance fixture");
    duckdb::vector<duckdb::vector<Value>> records;
    for (auto& row:*data) {
        auto& params=records.emplace_back();
        for (idx_t col=0;col<data->ColumnCount();++col) params.push_back(row.GetBaseValue(col));
    }
    timer.restart();
    {
        DuckDB db(file);
        Connection conn(db);
        setup(conn);
        timer.mark("open_config");
        duckExec(conn,"BEGIN");
        duckExec(conn,ddl);
        timer.mark("ddl");
        if (route=="inst-prepare") {
            std::string sql="INSERT INTO iInstSD VALUES (?";
            for (size_t col=1;col<data->ColumnCount();++col) sql+=",?";
            auto stmt=conn.Prepare(sql+")");
            require(!stmt->HasError(),stmt->GetError());
            for (auto& params:records) {
                auto result=stmt->Execute(params,false);
                require(!result->HasError(),result->GetError());
            }
        } else {
            Appender out(conn,"iInstSD");
            for (const auto& params:records) {
                out.BeginRow();
                for (const auto& value:params) out.Append(value);
                out.EndRow();
            }
            out.Close();
        }
        timer.mark("encode_execute");
        duckExec(conn,"COMMIT");
        timer.mark("final_commit");
    }
    timer.mark("close");
    DuckDB restored(file);
    Connection verify(restored);
    auto loaded=verify.Query("SELECT * FROM iInstSD ORDER BY _order_sd");
    require(!loaded->HasError() && loaded->RowCount()==records.size(),"Instance reopen count");
    for (idx_t index=0;index<records.size();++index)
        for(idx_t col=0;col<data->ColumnCount();++col)
            require(Value::NotDistinctFrom(loaded->GetValue(col,index),records[index][col]),"Instance content");
}

int main(int argc,char** argv) try {
    if (argc!=6) return 2;
    const std::string route=argv[1],file=argv[2],seed=argv[3];
    require(file==":memory:" || !std::filesystem::exists(file),"refuse overwrite");
    require(std::filesystem::is_regular_file(seed),"missing seed");
    Times timer;
    if (route=="inst-prepare" || route=="inst-append") instanceUnit(route,file,seed,timer);
    else {
        auto nets=loadNested(seed);
        size_t count=std::stoul(argv[4]);
        require(nets.size()==677 && count<=nets.size(),"Net fixture size");
        nets.resize(count);
        if (route=="sqlite" || route=="sqlite-single") sqliteUnit(route,file,columnDDL(argv[5]),nets,timer);
        else if (route=="nested" || route=="nested-preopen") nestedUnit(route,file,nets,timer);
        else throw std::runtime_error("unknown route");
    }
    timer.report();
    return 0;
} catch (const std::exception& error) { std::cerr<<error.what()<<'\n';return 1; }
