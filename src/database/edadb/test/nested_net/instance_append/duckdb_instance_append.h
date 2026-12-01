#pragma once

#include <limits>
#include <stdexcept>
#include <type_traits>

#include "edadb_idb_schema.h"

namespace idb::edadb_adapter::detail {

template <typename Field>
void appendFlatField(duckdb::Appender& appender, Field* field)
{
    using Traits = edadb::StoreProperty<Field>;
    static_assert(!Traits::has_vector, "Appender requires a single physical table");
    if constexpr (Traits::is_shadow) {
        using Storage = typename Traits::StoreType;
        if (!field) {
            appendFlatField(appender, static_cast<Storage*>(nullptr));
        } else {
            Storage storage{};
            if (!storage.toShadow(field)) throw std::runtime_error("inline Shadow conversion failed");
            appendFlatField(appender, &storage);
        }
    } else if constexpr (Traits::is_inline) {
        using Metadata = edadb::TypeMetaData<Field>;
        if (field) {
            boost::fusion::for_each(Metadata::getVal(field), [&](auto member) {
                using Info = edadb::ScalarTypeInfo<std::remove_pointer_t<decltype(member)>>;
                appendFlatField(appender, Info::getCppPtr2Bind(member));
            });
        } else {
            boost::fusion::for_each(Metadata::tuple_type_pair(), [&](const auto& item) {
                using Slot = typename std::decay_t<decltype(item)>::first_type;
                using Leaf = typename edadb::ScalarTypeInfo<std::remove_pointer_t<Slot>>::CppType;
                appendFlatField(appender, static_cast<Leaf*>(nullptr));
            });
        }
    } else if (!field) {
        appender.Append(nullptr);
    } else if constexpr (std::is_enum_v<Field>) {
        appender.Append(static_cast<std::underlying_type_t<Field>>(*field));
    } else if constexpr (std::is_same_v<Field, std::string>) {
        if (field->size() > std::numeric_limits<uint32_t>::max()) throw std::length_error("DuckDB string too long");
        appender.Append(field->data(), static_cast<uint32_t>(field->size()));
    } else {
        appender.Append(*field);
    }
}

inline bool appendInstances(const std::vector<IdbInstance*>& instances) try
{
    using Storage = edadb::Shadow<IdbInstance>;
    edadb::DbStatement statement;
    if (!edadb::DbManager::i().initStatement(statement)) return false;
    auto connection = statement.db.lock();
    if (!connection || instances.size() > std::numeric_limits<uint32_t>::max()) return false;
    duckdb::Appender appender(*connection, edadb::TypeMetaData<Storage>::table_name());
    for (uint32_t index = 0; index < instances.size(); ++index) {
        Storage storage;
        if (!storage.toShadow(instances[index], &index)) return false;
        appender.BeginRow();
        appendFlatField(appender, &storage);
        appender.EndRow();
    }
    appender.Close();
    return true;
} catch (const std::exception& error) {
    std::cerr << "DuckDB Instance Appender: " << error.what() << '\n';
    return false;
}

}  // namespace idb::edadb_adapter::detail
