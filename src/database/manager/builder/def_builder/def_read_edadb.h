/**
 * @file def_read_edadb.h
 * @author Zhiyi Wang (zhiyiwang@aliyun.com)
 * @brief  def read from edadb database
 * @version 0.1
 */

#pragma once

#include "def_read.h"
#include "edadb_idb_init.h"

namespace idb {

class DefReadEdadb : public DefRead
{
public:
    DefReadEdadb(IdbDefService* def_service);
    virtual ~DefReadEdadb() = default;
  
    /**
     * @brief build def from edadb database:
     *   Restore all design data from EDADB without scanning a reference DEF.
     * @param edadb_path edadb database path
     * @param path legacy DEF path, retained for interface compatibility; not read
     * @return true if success, false otherwise
     */
    bool createDbFromEdadb(const char* edadb_path, const char* path);

protected:
    /**
     * @brief create database by edadb database
     * @param edadb_path edadb database path
     * @return true if success, false otherwise
     */
    bool createDbByEdadb(const char* edadb_path);

protected:
    bool readIdbDesign(void);
    bool readIdbDie(void);
    bool readIdbRow(void);
    bool readIdbTrackGrid(void);
    bool readIdbGCellGrid(void);
    bool readIdbVia(void);
    bool readIdbInstance(void);
    bool readIdbPin(void);
    bool readIdbBlockage(void);
    bool readIdbRegion(void);
    bool readIdbSlot(void);
    bool readIdbGroup(void);
    bool readIdbFill(void);
    bool readIdbSpecialNet(void);
    bool readIdbNet(void);

private:
    bool _ordered_scan = false;

}; // class DefReadEdadb



} // namespace idb
