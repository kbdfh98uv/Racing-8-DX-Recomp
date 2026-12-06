// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <algorithm>
#include <array>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <limits>
#include <map>
#include <span>
#include <stdexcept>
#include <string>
#include <string_view>
#include <unordered_set>
#include <utility>
#include <vector>

namespace KartRuntime {
// Read-only native RomFS reader. Input is an already decrypted raw RomFS
// image, not NCA/IVFC. Mount once; serialized caller access to the stream.
class NativeRomFs {
    static constexpr uint32_t Nil=0xffffffffu;
    static constexpr uint64_t MetadataLimit=64ull*1024*1024;
    static constexpr uint64_t PathBudget=64ull*1024*1024;
    static constexpr size_t EntryLimit=1000000;
    struct Range {uint64_t offset,size;};
    struct Dir {uint32_t parent,sibling,child,first_file;std::string name;};
    struct File {uint32_t parent,sibling;uint64_t offset,size;std::string name;};
    std::ifstream stream_;
    uint64_t size_=0,data_=0;
    std::array<Range,4> tables_{};
    std::map<std::string,Range,std::less<>> files_;
    std::unordered_set<std::string> dirs_;
    static void Check(bool yes,const char* why){if(!yes)throw std::runtime_error(why);}
    static bool Contains(uint64_t total,uint64_t off,uint64_t len){return off<=total&&len<=total-off;}
    static uint64_t Le(std::span<const uint8_t> b,uint64_t off,unsigned n){
        Check(Contains(b.size(),off,n),"RomFS truncated field");
        uint64_t x=0;for(unsigned i=0;i<n;++i)x|=uint64_t(b[off+i])<<(i*8);return x;
    }
    void ReadAt(uint64_t off,std::span<uint8_t> dst){
        Check(Contains(size_,off,dst.size()),"RomFS read outside image");
        if(dst.empty())return;
        Check(off<=uint64_t(std::numeric_limits<std::streamoff>::max())&&
              dst.size()<=size_t(std::numeric_limits<std::streamsize>::max()),"RomFS stream range");
        stream_.clear();stream_.seekg(static_cast<std::streamoff>(off));
        Check(bool(stream_),"RomFS seek failed");
        stream_.read(reinterpret_cast<char*>(dst.data()),static_cast<std::streamsize>(dst.size()));
        Check(bool(stream_),"RomFS short read");
    }
    static std::string Name(std::span<const uint8_t> b,size_t off,size_t n,bool root){
        Check(n<=255&&Contains(b.size(),off,n),"RomFS invalid name length");
        std::string name(reinterpret_cast<const char*>(b.data()+off),n);
        Check(root?name.empty():(!name.empty()&&name!="."&&name!=".."&&name.find('/')==std::string::npos&&name.find('\\')==std::string::npos&&name.find('\0')==std::string::npos),"RomFS invalid name");
        return name;
    }
    static bool Overlap(Range a,Range b){return a.size&&b.size&&a.offset<b.offset+b.size&&b.offset<a.offset+a.size;}
    std::map<uint32_t,Dir> ParseDirs(std::span<const uint8_t>b){
        std::map<uint32_t,Dir> out;
        size_t off=0;
        while(off<b.size()){
            Check(out.size()<EntryLimit&&Contains(b.size(),off,24),"RomFS invalid directory table");
            uint32_t n=static_cast<uint32_t>(Le(b,off+20,4));
            Dir d{uint32_t(Le(b,off,4)),uint32_t(Le(b,off+4,4)),uint32_t(Le(b,off+8,4)),uint32_t(Le(b,off+12,4)),Name(b,off+24,n,off==0)};
            out.emplace(static_cast<uint32_t>(off),std::move(d));
            off+=24+((size_t(n)+3)&~size_t(3));
            Check(off<=b.size(),"RomFS truncated directory padding");
        }
        return out;
    }
    std::map<uint32_t,File> ParseFiles(std::span<const uint8_t>b){
        std::map<uint32_t,File> out;
        size_t off=0;
        while(off<b.size()){
            Check(out.size()<EntryLimit&&Contains(b.size(),off,32),"RomFS invalid file table");
            uint32_t n=static_cast<uint32_t>(Le(b,off+28,4));
            uint64_t relative=Le(b,off+8,8),len=Le(b,off+16,8);
            Check(Contains(size_-data_,relative,len),"RomFS invalid file extent");
            Range payload{data_+relative,len};
            Check(payload.offset>=0x50,"RomFS data overlaps header");
            for(auto table:tables_)Check(!Overlap(payload,table),"RomFS data overlaps metadata");
            File f{uint32_t(Le(b,off,4)),uint32_t(Le(b,off+4,4)),payload.offset,len,Name(b,off+32,n,false)};
            out.emplace(static_cast<uint32_t>(off),std::move(f));
            off+=32+((size_t(n)+3)&~size_t(3));
            Check(off<=b.size(),"RomFS truncated file padding");
        }
        return out;
    }
public:
    explicit NativeRomFs(const std::filesystem::path& path):stream_(path,std::ios::binary){
        Check(bool(stream_),"RomFS open failed");
        stream_.seekg(0,std::ios::end);const auto end=stream_.tellg();
        Check(end>=0,"RomFS size failed");size_=static_cast<uint64_t>(end);
        std::array<uint8_t,80> header{};ReadAt(0,header);
        Check(Le(header,0,8)==80,"RomFS bad header");
        uint64_t meta=0;
        for(unsigned i=0;i<4;++i){
            auto& t=tables_[i];t={Le(header,8+i*16,8),Le(header,16+i*16,8)};
            Check(t.offset>=80&&Contains(size_,t.offset,t.size)&&t.size<=MetadataLimit-meta&&!(t.size&3),"RomFS invalid table range");
            meta+=t.size;
            for(unsigned j=0;j<i;++j)Check(!Overlap(t,tables_[j]),"RomFS overlapping tables");
        }
        data_=Le(header,72,8);Check(data_>=80&&data_<=size_,"RomFS invalid data start");
        std::vector<uint8_t> dm(tables_[1].size),fm(tables_[3].size);
        ReadAt(tables_[1].offset,dm);ReadAt(tables_[3].offset,fm);
        auto dirs=ParseDirs(dm);auto files=ParseFiles(fm);
        Check(dirs.contains(0)&&dirs.at(0).sibling==Nil&&(dirs.at(0).parent==0||dirs.at(0).parent==Nil),"RomFS invalid root");
        // Each record must be reached exactly once through its parent/sibling chain.
        struct Work {uint32_t id;std::string path;};
        std::vector<Work> queue{{0,"/"}};
        std::unordered_set<uint32_t> seen_dir{0},seen_file;
        dirs_.insert("/");uint64_t paths=1;
        auto child_path=[&](const std::string& parent,const std::string& name){
            Check(parent.size()+name.size()+1<=4096,"RomFS path too long");
            std::string path=parent+(parent=="/"?"":"/")+name;
            Check(path.size()<=PathBudget-paths,"RomFS path budget exceeded");
            paths+=path.size();return path;
        };
        while(!queue.empty()){
            Work w=std::move(queue.back());queue.pop_back();
            const auto& d=dirs.at(w.id);
            for(uint32_t f=d.first_file;f!=Nil;){
                Check(files.contains(f)&&seen_file.insert(f).second,"RomFS invalid/cyclic file chain");
                const auto& x=files.at(f);Check(x.parent==w.id,"RomFS wrong file parent");
                auto path=child_path(w.path,x.name);
                Check(!dirs_.contains(path)&&files_.emplace(std::move(path),Range{x.offset,x.size}).second,"RomFS duplicate path");
                f=x.sibling;
            }
            for(uint32_t id=d.child;id!=Nil;){
                Check(dirs.contains(id)&&seen_dir.insert(id).second,"RomFS invalid/cyclic directory chain");
                const auto& x=dirs.at(id);Check(x.parent==w.id,"RomFS wrong directory parent");
                auto path=child_path(w.path,x.name);
                Check(!files_.contains(path)&&dirs_.insert(path).second,"RomFS duplicate path");
                queue.push_back({id,std::move(path)});id=x.sibling;
            }
        }
        Check(seen_dir.size()==dirs.size()&&seen_file.size()==files.size(),"RomFS orphaned records");
    }
    uint64_t RawSize() const{return size_;}
    void ReadRaw(uint64_t offset,std::span<uint8_t> dst){ReadAt(offset,dst);}
    size_t FileCount() const{return files_.size();}
    bool Exists(std::string_view path) const{return files_.contains(path);}
    uint64_t FileSize(std::string_view path) const{
        auto it=files_.find(path);Check(it!=files_.end(),"RomFS file not found");return it->second.size;
    }
    // Short read at EOF; never reads beyond the declared file extent.
    size_t Read(std::string_view path,uint64_t offset,std::span<uint8_t> dst){
        auto it=files_.find(path);Check(it!=files_.end(),"RomFS file not found");
        auto f=it->second;
        if(offset>=f.size)return 0;
        const size_t n=static_cast<size_t>(std::min<uint64_t>(dst.size(),f.size-offset));
        ReadAt(f.offset+offset,dst.first(n));return n;
    }
};
} // namespace KartRuntime
