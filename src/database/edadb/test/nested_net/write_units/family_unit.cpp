#include "duckdb.hpp"
#include <chrono>
#include <iostream>
#include <stdexcept>
using namespace duckdb;

static unique_ptr<MaterializedQueryResult> run(Connection& conn,const std::string& sql) {
    auto result=conn.Query(sql);
    if (result->HasError()) throw std::runtime_error(result->GetError());
    return result;
}

static Value parameter(Value value,const std::string& mode) {
    if (value.IsNull()) return (mode=="null" || mode=="backend")?Value():value;
    if (mode!="wide" && mode!="backend") return value;
    switch (value.type().id()) {
        case LogicalTypeId::UTINYINT: case LogicalTypeId::USMALLINT: case LogicalTypeId::UINTEGER:
            return value.DefaultCastAs(LogicalType::UBIGINT);
        case LogicalTypeId::TINYINT: case LogicalTypeId::SMALLINT: case LogicalTypeId::INTEGER:
            return value.DefaultCastAs(LogicalType::BIGINT);
        default:return value;
    }
}

struct InputTable {
    std::string name,ddl;
    idx_t columns;
    vector<vector<Value>> records;
};

int main(int argc,char** argv) try {
    if (argc!=4) return 2;
    const std::string family=argv[2],mode=argv[3];
    if (family!="iInstSD" && family!="iSpecNetSD") return 2;
    if (mode!="exact" && mode!="null" && mode!="wide" && mode!="backend" && mode!="append") return 2;
    DuckDB seed(argv[1]),database(nullptr);
    Connection source(seed),dest(database);
    run(source,"SET threads=1");
    run(dest,"SET threads=1");
    const auto filter=" WHERE starts_with(table_name,'"+family+"')";
    auto metadata=run(source,"SELECT table_name,sql FROM duckdb_tables()"+filter+" ORDER BY length(table_name),table_name");
    vector<InputTable> tables;
    run(dest,"BEGIN");
    for(idx_t index=0;index<metadata->RowCount();++index) {
        auto name=metadata->GetValue(0,index).ToString();
        auto ddl=metadata->GetValue(1,index).ToString();
        run(dest,ddl);
        auto input=run(source,"SELECT * FROM "+name+" ORDER BY rowid");
        InputTable table{name,ddl,input->ColumnCount(),{}};
        for(auto& row:*input) {
            auto& record=table.records.emplace_back();
            for(idx_t col=0;col<table.columns;++col) record.push_back(parameter(row.GetBaseValue(col),mode));
        }
        tables.push_back(std::move(table));
    }
    auto indexes=run(source,"SELECT sql FROM duckdb_indexes()"+filter);
    for(idx_t index=0;index<indexes->RowCount();++index) run(dest,indexes->GetValue(0,index).ToString());
    run(dest,"COMMIT");
    run(dest,"BEGIN");
    auto begin=std::chrono::steady_clock::now();
    size_t count=0;
    for(auto& table:tables) {
        count+=table.records.size();
        if(mode=="append") {
            Appender out(dest,table.name);
            for(auto& params:table.records) {
                out.BeginRow();
                for(const auto& value:params) out.Append(value);
                out.EndRow();
            }
            out.Close();
        } else {
            std::string sql="INSERT INTO "+table.name+" VALUES (?";
            for(idx_t col=1;col<table.columns;++col) sql+=",?";
            auto stmt=dest.Prepare(sql+")");
            if(stmt->HasError()) throw std::runtime_error(stmt->GetError());
            for(auto& params:table.records) {
                auto result=stmt->Execute(params,false);
                if(result->HasError()) throw std::runtime_error(result->GetError());
            }
        }
    }
    auto end=std::chrono::steady_clock::now();
    run(dest,"COMMIT");
    if(count!=(family=="iInstSD"?2604:1346) || tables.size()!=(family=="iInstSD"?1:7))
        throw std::runtime_error("unexpected input size");
    for(const auto& table:tables) {
        auto sql="SELECT * FROM "+table.name+" ORDER BY ALL";
        auto original=run(source,sql),restored=run(dest,sql);
        if(original->RowCount()!=restored->RowCount()) throw std::runtime_error("count mismatch");
        for(idx_t row=0;row<original->RowCount();++row)
            for(idx_t col=0;col<table.columns;++col)
                if(!Value::NotDistinctFrom(original->GetValue(col,row),restored->GetValue(col,row)))
                    throw std::runtime_error("value mismatch "+table.name);
    }
    std::cout<<"UNIT\t"<<family<<'\t'<<mode<<'\t'<<count<<'\t'
             <<std::chrono::duration<double,std::milli>(end-begin).count()<<'\n';
    return 0;
} catch(const std::exception& err){ std::cerr<<err.what()<<'\n';return 1; }
