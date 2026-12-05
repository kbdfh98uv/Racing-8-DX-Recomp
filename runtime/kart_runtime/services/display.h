// SPDX-License-Identifier: GPL-3.0-or-later
// kart-recomp runtime: the display service ("vi:m", "vi:u", "vi:s") and its buffer queues ("IHOSBinderDriver")
// (docs/NATIVE_ENGINE.md, "native services").
//
// The game opens the default display, opens its layer (made by the applet manager) and gets a "native window": an Android-style
// parcel naming a buffer-queue binder. Its graphics driver connects to that queue and registers its window textures with it at
// boot. Frames are not queued here: the engine's renderer takes the game's window acquire and present calls directly (native
// graphics queue), so the queue only has to answer the setup transactions the way the console's does. Vsync: the display's event
// is signalled once per refresh by the engine's display clock (`Vsync`).
#pragma once

#include <array>
#include <cstring>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

#include "../native_kernel.h"

namespace KartRuntime::Services {

class Display {
public:
    static constexpr uint32_t ResultOperationFailed = 114 | (6u << 9);
    static constexpr uint32_t ResultNotFound = 114 | (7u << 9);
    static constexpr uint32_t ResultPermissionDenied = 114 | (5u << 9);

    explicit Display(NativeKernel& k) : kernel{k} {}

    /// The applet manager's CreateManagedDisplayLayer: a layer on the default display.
    uint64_t CreateLayer() {
        std::scoped_lock lk{mutex};
        const uint64_t id = next_layer++;
        layers[id] = next_binder++;
        return id;
    }
    /// Called once per display refresh.
    void Vsync() {
        std::scoped_lock lk{mutex};
        for (auto& [id, e] : vsync_events) e->Signal();
    }

    std::shared_ptr<Service> Root(const char* name, uint32_t get_display_service_cmd) {
        auto s = std::make_shared<Service>(name);
        s->On(get_display_service_cmd, [this](Context& c) { c.PushInterface(ApplicationDisplayService()); });
        return s;
    }

    /// Parcels: header {data size, data offset, objects size, objects offset}, then 4-byte aligned values.
    class ParcelReader {
    public:
        explicit ParcelReader(const std::vector<uint8_t>& d) : data{d} {
            uint32_t offset = 0;
            if (data.size() >= 16) std::memcpy(&offset, data.data() + 4, 4);
            pos = offset;
            // Interface token: u32 strict-mode policy, u32 length, UTF-16 characters + terminator, aligned.
            Read<uint32_t>();
            const uint32_t len = Read<uint32_t>();
            pos += (static_cast<size_t>(len) + 1) * 2;
            pos = (pos + 3) & ~size_t{3};
        }
        template <typename T>
        T Read() {
            T v{};
            if (pos + sizeof(T) <= data.size()) std::memcpy(&v, data.data() + pos, sizeof(T));
            pos = (pos + sizeof(T) + 3) & ~size_t{3};
            return v;
        }
        std::vector<uint8_t> ReadBytes(size_t n) {
            std::vector<uint8_t> out(n);
            if (pos + n <= data.size()) std::memcpy(out.data(), data.data() + pos, n);
            pos = (pos + n + 3) & ~size_t{3};
            return out;
        }

    private:
        const std::vector<uint8_t>& data;
        size_t pos = 0;
    };
    class ParcelWriter {
    public:
        template <typename T>
        void Write(const T& v) {
            const size_t at = data.size();
            data.resize(at + ((sizeof(T) + 3) & ~size_t{3}));
            std::memcpy(data.data() + at, &v, sizeof(T));
        }
        void WriteBytes(const std::vector<uint8_t>& b) {
            const size_t at = data.size();
            data.resize(at + ((b.size() + 3) & ~size_t{3}));
            std::memcpy(data.data() + at, b.data(), b.size());
        }
        void WriteObjectSlot() { objects.resize(objects.size() + 4); }
        std::vector<uint8_t> Serialize() const {
            std::vector<uint8_t> out(16 + data.size() + objects.size());
            const uint32_t h[4]{static_cast<uint32_t>(data.size()), 16, static_cast<uint32_t>(objects.size()),
                                static_cast<uint32_t>(16 + data.size())};
            std::memcpy(out.data(), h, 16);
            std::memcpy(out.data() + 16, data.data(), data.size());
            if (!objects.empty()) std::memcpy(out.data() + 16 + data.size(), objects.data(), objects.size());
            return out;
        }

    private:
        std::vector<uint8_t> data, objects;
    };

    /// One buffer queue (the producer side the game's graphics driver talks to).
    struct Queue {
        bool connected = false;
        int32_t api = 0;
        int32_t buffer_count = 0;
        std::map<int32_t, std::vector<uint8_t>> buffers; ///< slot -> flattened graphic buffer as registered
        int32_t next_slot = 0;
        std::shared_ptr<Event> buffer_event;
    };
    /// Android status codes.
    static constexpr int32_t NoError = 0, BadValue = -22, NoInit = -19;

    std::vector<uint8_t> Transact(int32_t binder, uint32_t code, const std::vector<uint8_t>& in) {
        std::scoped_lock lk{mutex};
        Queue& q = queues[binder];
        ParcelReader r{in};
        ParcelWriter w;
        int32_t status = NoError;
        switch (code) {
        case 10: { // Connect(listener?, api, producer controlled by app) -> QueueBufferOutput
            r.Read<uint8_t>();
            q.api = r.Read<int32_t>();
            q.connected = true;
            const uint32_t out[4]{1, 1, 0, 0}; // width, height (default 1x1), transform hint, pending buffers
            w.Write(out);
            break;
        }
        case 11: // Disconnect(api)
            q.connected = false;
            break;
        case 14: { // SetPreallocatedBuffer(slot, object: valid flag, flattened size, buffer)
            const int32_t slot = r.Read<int32_t>();
            if (r.Read<uint32_t>() != 0) {
                const int64_t size = r.Read<int64_t>();
                if (size > 0 && size < 0x1000) q.buffers[slot] = r.ReadBytes(static_cast<size_t>(size));
            } else {
                q.buffers.erase(slot);
            }
            break;
        }
        case 1: { // RequestBuffer(slot) -> flattened buffer
            const int32_t slot = r.Read<int32_t>();
            const auto it = q.buffers.find(slot);
            if (it == q.buffers.end()) {
                w.Write<uint32_t>(0);
            } else {
                w.Write<uint32_t>(1);
                w.Write<int64_t>(static_cast<int64_t>(it->second.size()));
                w.WriteBytes(it->second);
            }
            break;
        }
        case 2: // SetBufferCount(count)
            q.buffer_count = r.Read<int32_t>();
            break;
        case 3: { // DequeueBuffer(async, w, h, format, usage) -> slot, fence (frames are not queued here: slots in turn)
            int32_t slot = 0;
            if (!q.buffers.empty()) {
                auto it = q.buffers.upper_bound(q.next_slot - 1);
                if (it == q.buffers.end()) it = q.buffers.begin();
                slot = it->first;
                q.next_slot = slot + 1;
            }
            w.Write<int32_t>(slot);
            w.Write<uint32_t>(1);                       // fence present
            w.Write<int64_t>(0x24);                     // flattened size of a fence
            std::array<uint8_t, 0x24> fence{};          // no sync points
            std::memset(fence.data() + 4, 0xFF, 4);     // first point: invalid id
            w.WriteBytes({fence.begin(), fence.end()});
            break;
        }
        case 7: { // QueueBuffer(slot, input) -> output
            const uint32_t out[4]{1, 1, 0, 0};
            w.Write(out);
            break;
        }
        case 8: // CancelBuffer
            break;
        case 9: { // Query(what)
            const int32_t what = r.Read<int32_t>();
            int32_t value = 0;
            switch (what) {
            case 0: value = 1; break;  // width (the queue's default 1x1)
            case 1: value = 1; break;  // height
            case 2: value = 1; break;  // format: RGBA8888
            case 3: value = 0; break;  // min undequeued buffers (synchronous queue)
            case 9: value = 0; break;  // consumer running behind
            case 10: value = 0; break; // consumer usage bits
            case 11: value = 0; break; // sticky transform
            case 12: value = 3; break; // (the emulator answered its max buffer count here)
            default: status = BadValue; break;
            }
            w.Write(value);
            break;
        }
        case 13: // GetBufferHistory
            break;
        default:
            status = BadValue;
            if (on_unknown_transaction) on_unknown_transaction(code);
            break;
        }
        w.Write(status);
        return w.Serialize();
    }

    std::function<void(uint32_t)> on_unknown_transaction;

private:
    std::shared_ptr<Service> ApplicationDisplayService() {
        auto s = std::make_shared<Service>("IApplicationDisplayService");
        s->On(100, [this](Context& c) { c.PushInterface(Binder()); });                                   // GetRelayService
        s->On(101, [](Context& c) { c.PushInterface(std::make_shared<Service>("ISystemDisplayService")); });
        s->On(102, [](Context& c) { c.PushInterface(std::make_shared<Service>("IManagerDisplayService")); });
        s->On(103, [this](Context& c) { c.PushInterface(Binder()); });                                   // GetIndirectDisplayTransactionService
        s->On(1010, [](Context& c) { // OpenDisplay(name)
            auto name = c.Pop<std::array<char, 0x40>>();
            name.back() = 0;
            const auto id = DisplayId(name.data());
            if (id < 0) return c.SetResult(ResultNotFound);
            c.Push<uint64_t>(static_cast<uint64_t>(id));
        });
        s->On(1011, [](Context& c) { c.Push<uint64_t>(0); }); // OpenDefaultDisplay
        s->Ok(1020);                                          // CloseDisplay
        s->Ok(1101);                                          // SetDisplayEnabled
        s->On(1102, [](Context& c) {                          // GetDisplayResolution
            c.Push<int64_t>(1920);
            c.Push<int64_t>(1080);
        });
        s->On(2020, [this](Context& c) { // OpenLayer(display name, layer id, aruid) -> native window parcel
            c.Pop<std::array<char, 0x40>>();
            const auto layer = c.Pop<uint64_t>();
            int32_t binder = 0;
            {
                std::scoped_lock lk{mutex};
                const auto it = layers.find(layer);
                if (it == layers.end()) return c.SetResult(ResultNotFound);
                binder = it->second;
            }
            c.Push<uint64_t>(WriteNativeWindow(c, binder));
        });
        s->Ok(2021); // CloseLayer
        s->On(2030, [this](Context& c) { // CreateStrayLayer(flags, display) -> layer id, parcel
            const uint64_t layer = CreateLayer();
            int32_t binder = 0;
            {
                std::scoped_lock lk{mutex};
                binder = layers[layer];
            }
            c.Push<uint64_t>(layer);
            c.Push<uint64_t>(WriteNativeWindow(c, binder));
        });
        s->Ok(2031);                                                      // DestroyStrayLayer
        s->On(2101, [](Context& c) {                                      // SetLayerScalingMode(mode, layer)
            const auto mode = c.Pop<uint32_t>();
            if (mode > 4) c.SetResult(ResultOperationFailed);
        });
        s->On(2102, [](Context& c) { // ConvertScalingMode
            static constexpr uint64_t table[]{0, 3, 1, 2, 4};
            const auto mode = c.Pop<uint32_t>();
            if (mode > 4) return c.SetResult(ResultOperationFailed);
            c.Push<uint64_t>(table[mode]);
        });
        s->On(5202, [this](Context& c) { // GetDisplayVsyncEvent(display): once per display
            const auto display = c.Pop<uint64_t>();
            std::scoped_lock lk{mutex};
            if (vsync_events.contains(display)) return c.SetResult(ResultPermissionDenied);
            auto e = std::make_shared<Event>(kernel, "vsync");
            vsync_events[display] = e;
            c.PushCopyObject(e);
        });
        return s;
    }

    std::shared_ptr<Service> Binder() {
        auto s = std::make_shared<Service>("IHOSBinderDriver");
        auto transact = [this](Context& c) { // TransactParcel(binder, code, in parcel, out parcel, flags)
            const auto binder = c.Pop<int32_t>();
            const auto code = c.Pop<uint32_t>();
            const auto in = c.ReadBuffer(0);
            const auto out = Transact(binder, code, in);
            c.WriteBuffer(out.data(), std::min(out.size(), c.WriteBufferSize(0)), 0);
        };
        s->On(0, transact);
        s->On(3, transact); // TransactParcelAuto
        s->Ok(1);           // AdjustRefcount
        s->On(2, [this](Context& c) { // GetNativeHandle(binder, type): the buffer-available event (always available here)
            const auto binder = c.Pop<int32_t>();
            std::scoped_lock lk{mutex};
            Queue& q = queues[binder];
            if (!q.buffer_event) {
                q.buffer_event = std::make_shared<Event>(kernel, "buffer available");
                q.buffer_event->Signal();
            }
            c.PushCopyObject(q.buffer_event);
        });
        return s;
    }

    static uint64_t WriteNativeWindow(Context& c, int32_t binder) {
        struct {
            uint32_t magic = 2, process_id = 1;
            uint64_t id = 0;
            uint32_t pad0[2]{};
            std::array<char, 8> dispdrv{'d', 'i', 's', 'p', 'd', 'r', 'v', '\0'};
            uint32_t pad1[2]{};
        } window;
        static_assert(sizeof(window) == 0x28);
        window.id = static_cast<uint64_t>(binder);
        ParcelWriter p;
        p.Write(window);
        p.WriteObjectSlot();
        const auto bytes = p.Serialize();
        c.WriteBuffer(bytes.data(), std::min(bytes.size(), c.WriteBufferSize(0)), 0);
        return bytes.size();
    }

    static int DisplayId(const std::string& name) {
        static const char* names[]{"Default", "External", "Edid", "Internal", "Null"};
        for (int i = 0; i < 5; ++i)
            if (name == names[i]) return i;
        return -1;
    }

    NativeKernel& kernel;
    std::mutex mutex;
    uint64_t next_layer = 1;
    int32_t next_binder = 1;
    std::map<uint64_t, int32_t> layers; ///< layer id -> binder id
    std::map<int32_t, Queue> queues;
    std::map<uint64_t, std::shared_ptr<Event>> vsync_events;
};

} // namespace KartRuntime::Services
