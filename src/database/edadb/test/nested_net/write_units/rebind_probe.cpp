#include <duckdb.hpp>
#include <cstdio>
#include <cstdlib>
#include <dlfcn.h>

static void event(const char* kind,const std::string& sql) {
    auto start=sql.find("INSERT INTO ");
    if (start!=0) return;
    start+=12;
    auto end=sql.find_first_of(" (",start);
    std::fprintf(stderr,"INSERT_PROBE\t%s\t%s\n",kind,sql.substr(start,end-start).c_str());
}

namespace duckdb {
unique_ptr<QueryResult> PreparedStatement::Execute(vector<Value>& values,bool streaming) {
    using Fn=unique_ptr<QueryResult>(*)(PreparedStatement*,vector<Value>&,bool);
    static auto call=reinterpret_cast<Fn>(dlsym(RTLD_NEXT,"_ZN6duckdb17PreparedStatement7ExecuteERNS_6vectorINS_5ValueELb1ESaIS2_EEEb"));
    if (!call) std::abort();
    event("execute",query);
    return call(this,values,streaming);
}

void ClientContext::RebindPreparedStatement(ClientContextLock& lock,const string& sql,
            shared_ptr<PreparedStatementData>& prepared,const PendingQueryParameters& params) {
    using Fn=void(*)(ClientContext*,ClientContextLock&,const string&,shared_ptr<PreparedStatementData>&,const PendingQueryParameters&);
    static auto call=reinterpret_cast<Fn>(dlsym(RTLD_NEXT,"_ZN6duckdb13ClientContext23RebindPreparedStatementERNS_17ClientContextLockERKNSt7__cxx1112basic_stringIcSt11char_traitsIcESaIcEEERNS_10shared_ptrINS_21PreparedStatementDataELb1EEERKNS_22PendingQueryParametersE"));
    if (!call) std::abort();
    event("rebind",sql);
    call(this,lock,sql,prepared,params);
}
}
