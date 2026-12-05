// SPDX-License-Identifier: GPL-3.0-or-later
// kart-recomp runtime: the file system service ("fsp-srv") for what the game opens through it after its content moved to the
// native file system: save data (IFileSystem / IFile / IDirectory) and system archives (IStorage: fonts, Mii resources)
// (docs/NATIVE_ENGINE.md, "native services").
//
// The service framing, paths, buffers and results are here; the storage itself comes from the engine (`FsBackend`): its save
// folders and its archive readers.
#pragma once

#include <array>
#include <cstring>
#include <memory>
#include <string>
#include <vector>

#include "../native_kernel.h"

namespace KartRuntime::Services {

class FsFile {
public:
    virtual ~FsFile() = default;
    virtual uint32_t Read(int64_t offset, void* out, uint64_t size, uint64_t* out_read) = 0;
    virtual uint32_t Write(int64_t offset, const void* in, uint64_t size, bool flush) = 0;
    virtual uint32_t Flush() = 0;
    virtual uint32_t SetSize(int64_t size) = 0;
    virtual uint32_t GetSize(int64_t* out) = 0;
};

class FsDirectory {
public:
    virtual ~FsDirectory() = default;
    /// Up to `max` 0x310-byte entries into `out`.
    virtual uint32_t Read(uint8_t* out, int64_t max, int64_t* out_count) = 0;
    virtual uint32_t GetEntryCount(int64_t* out) = 0;
};

class FsFileSystem {
public:
    virtual ~FsFileSystem() = default;
    virtual uint32_t CreateFile(const std::string& path, int64_t size) = 0;
    virtual uint32_t DeleteFile(const std::string& path) = 0;
    virtual uint32_t CreateDirectory(const std::string& path) = 0;
    virtual uint32_t DeleteDirectory(const std::string& path) = 0;
    virtual uint32_t DeleteDirectoryRecursively(const std::string& path) = 0;
    virtual uint32_t CleanDirectoryRecursively(const std::string& path) = 0;
    virtual uint32_t RenameFile(const std::string& from, const std::string& to) = 0;
    virtual uint32_t GetEntryType(const std::string& path, uint32_t* out) = 0;
    virtual uint32_t OpenFile(const std::string& path, uint32_t mode, std::shared_ptr<FsFile>* out) = 0;
    virtual uint32_t OpenDirectory(const std::string& path, uint32_t mode, std::shared_ptr<FsDirectory>* out) = 0;
    virtual uint32_t Commit() = 0;
    virtual uint32_t GetFreeSpaceBytes(int64_t* out) = 0;
    virtual uint32_t GetTotalSpace(int64_t* out) = 0;
    virtual uint32_t GetFileTimeStampRaw(const std::string& path, std::array<uint8_t, 0x20>* out) = 0;
};

class FsStorage {
public:
    virtual ~FsStorage() = default;
    virtual uint32_t Read(int64_t offset, void* out, uint64_t size) = 0;
    virtual uint32_t GetSize(int64_t* out) = 0;
};

class FsBackend {
public:
    virtual ~FsBackend() = default;
    /// SetCurrentProcess
    virtual uint32_t SetProcess(uint64_t pid) = 0;
    /// OpenSaveDataFileSystem(space id, 0x40-byte save data attribute)
    virtual uint32_t OpenSaveData(uint8_t space, const std::array<uint8_t, 0x40>& attribute, std::shared_ptr<FsFileSystem>* out) = 0;
    /// OpenDataStorageByDataId(storage id, data id): a system archive (fonts, Mii data)
    virtual uint32_t OpenDataStorage(uint8_t storage_id, uint64_t data_id, std::shared_ptr<FsStorage>* out) = 0;
    /// CreateSaveDataFileSystem(attribute, creation info, meta info)
    virtual uint32_t CreateSaveData(const std::array<uint8_t, 0x40>& attribute, const std::array<uint8_t, 0x40>& creation) = 0;
};

class FileSystemService {
public:
    explicit FileSystemService(std::shared_ptr<FsBackend> b) : backend{std::move(b)} {}

    std::shared_ptr<Service> Root(const char* name) {
        auto s = std::make_shared<Service>(name);
        s->serialize = false;
        s->On(1, [this](Context& c) { c.SetResult(backend->SetProcess(c.Pid())); }); // SetCurrentProcess (the sender's process)
        s->On(22, [this](Context& c) { // CreateSaveDataFileSystem(creation info, attribute, meta) - the emulator's order
            const auto creation = c.Pop<std::array<uint8_t, 0x40>>();
            const auto attr = c.Pop<std::array<uint8_t, 0x40>>();
            c.SetResult(backend->CreateSaveData(attr, creation));
        });
        auto open_save = [this](Context& c) { // OpenSaveDataFileSystem(space id u8, attribute)
            const auto space = c.Pop<uint8_t>();
            c.args.Skip(7);
            const auto attr = c.Pop<std::array<uint8_t, 0x40>>();
            std::shared_ptr<FsFileSystem> fs;
            if (const uint32_t r = backend->OpenSaveData(space, attr, &fs); r != 0) return c.SetResult(r);
            c.PushInterface(FileSystem(fs));
        };
        s->On(51, open_save);
        s->On(53, open_save); // OpenReadOnlySaveDataFileSystem
        s->On(202, [this](Context& c) { // OpenDataStorageByDataId(storage id u8, data id u64)
            const auto storage = c.Pop<uint8_t>();
            const auto id = c.Pop<uint64_t>();
            std::shared_ptr<FsStorage> st;
            if (const uint32_t r = backend->OpenDataStorage(storage, id, &st); r != 0) return c.SetResult(r);
            c.PushInterface(Storage(st));
        });
        s->On(27, [](Context& c) { c.Push<uint8_t>(0); }); // IsExFatSupported
        s->On(631, [](Context& c) { c.Push<uint8_t>(0); }); // IsSdCardAccessible
        s->Ok(1003);                                          // DisableAutoSaveDataCreation
        s->Ok(1004);                                          // SetGlobalAccessLogMode
        s->On(1005, [](Context& c) { c.Push<uint32_t>(0); }); // GetGlobalAccessLogMode: off
        s->Ok(1006);                                          // OutputAccessLogToSdCard
        s->On(1011, [](Context& c) { c.Push<uint32_t>(0); }); // GetProgramIndexForAccessLog (index, count)
        s->Ok(1016);                                          // FlushAccessLogOnSdCard
        return s;
    }

    /// The path argument: a 0x301-byte string in the first X (pointer) buffer.
    static std::string Path(Context& c, size_t i = 0) {
        const auto raw = c.ReadBuffer(i);
        return std::string(reinterpret_cast<const char*>(raw.data()), strnlen(reinterpret_cast<const char*>(raw.data()), raw.size()));
    }

    std::shared_ptr<Service> FileSystem(std::shared_ptr<FsFileSystem> fs) {
        auto s = std::make_shared<Service>("IFileSystem");
        s->On(0, [fs](Context& c) { // CreateFile(option, size)
            c.Pop<int32_t>();
            const auto size = c.Pop<int64_t>();
            c.SetResult(fs->CreateFile(Path(c), size));
        });
        s->On(1, [fs](Context& c) { c.SetResult(fs->DeleteFile(Path(c))); });
        s->On(2, [fs](Context& c) { c.SetResult(fs->CreateDirectory(Path(c))); });
        s->On(3, [fs](Context& c) { c.SetResult(fs->DeleteDirectory(Path(c))); });
        s->On(4, [fs](Context& c) { c.SetResult(fs->DeleteDirectoryRecursively(Path(c))); });
        s->On(5, [fs](Context& c) { c.SetResult(fs->RenameFile(Path(c, 0), Path(c, 1))); });
        s->On(7, [fs](Context& c) { // GetEntryType
            uint32_t type = 0;
            if (const uint32_t r = fs->GetEntryType(Path(c), &type); r != 0) return c.SetResult(r);
            c.Push<uint32_t>(type);
        });
        s->On(8, [fs](Context& c) { // OpenFile(mode)
            const auto mode = c.Pop<uint32_t>();
            std::shared_ptr<FsFile> f;
            if (const uint32_t r = fs->OpenFile(Path(c), mode, &f); r != 0) return c.SetResult(r);
            c.PushInterface(File(f));
        });
        s->On(9, [fs](Context& c) { // OpenDirectory(mode)
            const auto mode = c.Pop<uint32_t>();
            std::shared_ptr<FsDirectory> d;
            if (const uint32_t r = fs->OpenDirectory(Path(c), mode, &d); r != 0) return c.SetResult(r);
            c.PushInterface(Directory(d));
        });
        s->On(10, [fs](Context& c) { c.SetResult(fs->Commit()); });
        s->On(11, [fs](Context& c) {
            int64_t v = 0;
            c.SetResult(fs->GetFreeSpaceBytes(&v));
            c.Push(v);
        });
        s->On(12, [fs](Context& c) {
            int64_t v = 0;
            c.SetResult(fs->GetTotalSpace(&v));
            c.Push(v);
        });
        s->On(13, [fs](Context& c) { c.SetResult(fs->CleanDirectoryRecursively(Path(c))); });
        s->On(14, [fs](Context& c) {
            std::array<uint8_t, 0x20> t{};
            if (const uint32_t r = fs->GetFileTimeStampRaw(Path(c), &t); r != 0) return c.SetResult(r);
            c.Push(t);
        });
        return s;
    }

    static std::shared_ptr<Service> File(std::shared_ptr<FsFile> f) {
        auto s = std::make_shared<Service>("IFile");
        s->On(0, [f](Context& c) { // Read(option, offset, size) -> bytes read
            c.Pop<uint32_t>();
            const auto offset = c.Pop<int64_t>();
            const auto size = c.Pop<int64_t>();
            if (offset < 0 || size < 0) return c.SetResult(2 | (6061u << 9)); // fs: invalid offset / size
            const size_t want = std::min<size_t>(static_cast<size_t>(size), c.WriteBufferSize(0));
            std::vector<uint8_t> buf(want);
            uint64_t got = 0;
            if (const uint32_t r = f->Read(offset, buf.data(), want, &got); r != 0) return c.SetResult(r);
            if (got) c.WriteBuffer(buf.data(), got, 0);
            c.Push<int64_t>(static_cast<int64_t>(got));
        });
        s->On(1, [f](Context& c) { // Write(option, offset, size)
            const auto option = c.Pop<uint32_t>();
            const auto offset = c.Pop<int64_t>();
            const auto size = c.Pop<int64_t>();
            auto data = c.ReadBuffer(0);
            if (offset < 0 || size < 0) return c.SetResult(2 | (6061u << 9));
            data.resize(std::min<size_t>(data.size(), static_cast<size_t>(size)));
            c.SetResult(f->Write(offset, data.data(), data.size(), (option & 1) != 0));
        });
        s->On(2, [f](Context& c) { c.SetResult(f->Flush()); });
        s->On(3, [f](Context& c) { c.SetResult(f->SetSize(c.Pop<int64_t>())); });
        s->On(4, [f](Context& c) {
            int64_t v = 0;
            if (const uint32_t r = f->GetSize(&v); r != 0) return c.SetResult(r);
            c.Push(v);
        });
        return s;
    }

    static std::shared_ptr<Service> Directory(std::shared_ptr<FsDirectory> d) {
        auto s = std::make_shared<Service>("IDirectory");
        s->On(0, [d](Context& c) { // Read -> entry count
            const int64_t max = static_cast<int64_t>(c.WriteBufferSize(0) / 0x310);
            std::vector<uint8_t> buf(static_cast<size_t>(max) * 0x310);
            int64_t n = 0;
            if (const uint32_t r = d->Read(buf.data(), max, &n); r != 0) return c.SetResult(r);
            if (n) c.WriteBuffer(buf.data(), static_cast<size_t>(n) * 0x310, 0);
            c.Push<int64_t>(n);
        });
        s->On(1, [d](Context& c) {
            int64_t n = 0;
            if (const uint32_t r = d->GetEntryCount(&n); r != 0) return c.SetResult(r);
            c.Push(n);
        });
        return s;
    }

    static std::shared_ptr<Service> Storage(std::shared_ptr<FsStorage> st) {
        auto s = std::make_shared<Service>("IStorage");
        s->serialize = false;
        s->On(0, [st](Context& c) { // Read(offset, length)
            const auto offset = c.Pop<int64_t>();
            const auto length = c.Pop<int64_t>();
            if (offset < 0 || length < 0) return c.SetResult(2 | (6061u << 9));
            const size_t want = std::min<size_t>(static_cast<size_t>(length), c.WriteBufferSize(0));
            std::vector<uint8_t> buf(want);
            if (const uint32_t r = st->Read(offset, buf.data(), want); r != 0) return c.SetResult(r);
            c.WriteBuffer(buf.data(), want, 0);
        });
        s->On(4, [st](Context& c) {
            int64_t v = 0;
            if (const uint32_t r = st->GetSize(&v); r != 0) return c.SetResult(r);
            c.Push<uint64_t>(static_cast<uint64_t>(v));
        });
        return s;
    }

private:
    std::shared_ptr<FsBackend> backend;
};

} // namespace KartRuntime::Services
