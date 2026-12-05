// SPDX-License-Identifier: GPL-3.0-or-later
// kart-recomp runtime: the applet manager as an application sees it ("appletOE": IApplicationProxy and its interfaces)
// (docs/NATIVE_ENGINE.md, "native services").
//
// What it does for the game: lifecycle messages (focus changed at start, operation / performance mode changed when the player
// switches graphics quality, exit) behind one event, the launch parameter with the preselected user, the game's display layer,
// the exit lock, and library applets - the controller applet (answered at once with the players the engine has connected), the
// error applet and any other (finished at once with no output). The engine's side comes in through `AppletHooks`.
#pragma once

#include <array>
#include <cstring>
#include <deque>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

#include "../native_kernel.h"

namespace KartRuntime::Services {

struct AppletHooks {
    uint64_t aruid = 0;                       ///< the game's applet resource user id (its process id)
    std::vector<uint8_t> preselected_user;    ///< launch parameter "account preselected user" (0x88 bytes)
    uint64_t desired_language = 0;            ///< GetDesiredLanguage
    std::array<char, 0x10> display_version{}; ///< GetDisplayVersion
    std::function<bool()> docked;             ///< operation mode
    std::function<uint32_t()> performance_mode;
    std::function<bool(uint64_t*)> create_layer; ///< CreateManagedDisplayLayer
    std::function<void(bool)> exit_locked;       ///< LockExit / UnlockExit
    std::function<void(uint32_t)> terminate_result; ///< SetTerminateResult (the game is about to stop on an error)
    std::function<void(const std::string&)> log;      ///< diagnostics
    struct ControllerArgs {
        int min_players = 1, max_players = 4;
        bool single = false;
        uint32_t style_set = 0; ///< allowed controller kinds (bit 0 pro, 1 handheld, 2 dual Joy-Con, 3 left, 4 right)
    };
    struct ControllerResult {
        int8_t player_count;
        uint32_t selected_id;
    };
    std::function<ControllerResult(const ControllerArgs&)> controller_applet;
    /// The web applet: an offline page of the game (its manual: document kind 1, a path inside the "html-document" archive;
    /// 2 = legal information, 3 = a system data page, with `title_id`) or a web address. Returns the exit reason (0 end button,
    /// 2 exit requested, 4 window closed) and the last address.
    struct WebRequest {
        uint32_t shim_kind = 0; ///< 1 shop, 2 login, 3 offline, 4 share, 5 web, 6 wifi, 7 lobby, 8 lhub
        uint32_t document_kind = 0;
        uint64_t title_id = 0;
        std::string document_path, url;
    };
    std::function<std::pair<uint32_t, std::string>(const WebRequest&)> web_applet;
    /// The Mii editor applet (id 0x12): its input storage (0x100 bytes) in, its output storage out. With no editor screen on the PC the
    /// engine answers like the emulated one did: "add a Mii" adds a random Mii to the database, "create" and "edit" hand one back.
    std::function<std::vector<uint8_t>(const std::vector<uint8_t>&)> mii_edit;
};

class Applets {
public:
    enum Message : uint32_t { Exit = 4, FocusStateChanged = 15, Resume = 16, OperationModeChanged = 30, PerformanceModeChanged = 31 };
    static constexpr uint32_t ResultNoDataInChannel = 128 | (2u << 9);
    static constexpr uint32_t ResultNoMessages = 128 | (3u << 9);

    Applets(NativeKernel& k, AppletHooks h) : kernel{k}, hooks{std::move(h)}, message_event{std::make_shared<Event>(k, "applet message")} {
        std::scoped_lock lk{mutex};
        UpdateEventLocked(); // the first focus message waits from the start
    }

    /// The engine changed docked / handheld (graphics quality): the game gets a message when it asked for one.
    void OnOperationModeChanged() {
        std::scoped_lock lk{mutex};
        if (operation_mode_notify) operation_mode_changed = true;
        if (performance_mode_notify) performance_mode_changed = true;
        UpdateEventLocked();
    }
    /// The engine asks the game to quit.
    void RequestExit() {
        std::scoped_lock lk{mutex};
        exit_requested = true;
        UpdateEventLocked();
    }

    std::shared_ptr<Service> Root(const char* name) {
        auto s = std::make_shared<Service>(name);
        s->On(0, [this](Context& c) { c.PushInterface(Proxy()); }); // OpenApplicationProxy
        s->On(1, [this](Context& c) { c.PushInterface(Proxy()); }); // OpenApplicationProxyOld
        return s;
    }

    /// An "IStorage": a byte buffer passed between the game and applets.
    class Storage : public Service {
    public:
        explicit Storage(std::vector<uint8_t> d) : Service{"IStorage"}, data{std::move(d)} {
            On(0, [this](Context& c) { c.PushInterface(Accessor()); }); // Open
            On(1, [this](Context& c) { c.PushInterface(Accessor()); }); // OpenTransferStorage
        }
        std::vector<uint8_t> data;

    private:
        std::shared_ptr<Service> Accessor() {
            auto a = std::make_shared<Service>("IStorageAccessor");
            auto self = std::static_pointer_cast<Storage>(shared_from_this());
            a->On(0, [self](Context& c) { c.Push<int64_t>(static_cast<int64_t>(self->data.size())); }); // GetSize
            a->On(10, [self](Context& c) {                                                         // Write(offset, buffer)
                const auto offset = c.Pop<int64_t>();
                const auto in = c.ReadBuffer(0);
                if (offset < 0 || static_cast<uint64_t>(offset) + in.size() > self->data.size()) return c.SetResult(128 | (503u << 9));
                std::memcpy(self->data.data() + offset, in.data(), in.size());
            });
            a->On(11, [self](Context& c) { // Read(offset) -> buffer
                const auto offset = c.Pop<int64_t>();
                const size_t want = c.WriteBufferSize(0);
                if (offset < 0 || static_cast<uint64_t>(offset) + want > self->data.size()) return c.SetResult(128 | (503u << 9));
                c.WriteBuffer(self->data.data() + offset, want, 0);
            });
            return a;
        }
    };

private:
    std::shared_ptr<Service> Proxy() {
        auto p = std::make_shared<Service>("IApplicationProxy");
        p->On(0, [this](Context& c) { c.PushInterface(CommonStateGetter()); });
        p->On(1, [this](Context& c) { c.PushInterface(SelfController()); });
        p->On(2, [this](Context& c) { c.PushInterface(WindowController()); });
        p->On(3, [](Context& c) { c.PushInterface(AudioController()); });
        p->On(4, [](Context& c) { c.PushInterface(std::make_shared<Service>("IDisplayController")); });
        p->On(10, [](Context& c) { c.PushInterface(std::make_shared<Service>("IProcessWindingController")); });
        p->On(11, [this](Context& c) { c.PushInterface(LibraryAppletCreator()); });
        p->On(20, [this](Context& c) { c.PushInterface(ApplicationFunctions()); });
        p->On(1000, [](Context& c) { c.PushInterface(std::make_shared<Service>("IDebugFunctions")); });
        return p;
    }

    std::shared_ptr<Service> CommonStateGetter() {
        auto s = std::make_shared<Service>("ICommonStateGetter");
        s->On(0, [this](Context& c) { c.PushCopyObject(message_event); }); // GetEventHandle
        s->On(1, [this](Context& c) {                                      // ReceiveMessage
            std::scoped_lock lk{mutex};
            const uint32_t m = PopMessageLocked();
            UpdateEventLocked();
            if (m == 0) return c.SetResult(ResultNoMessages);
            c.Push<uint32_t>(m);
        });
        s->On(5, [this](Context& c) { c.Push<uint8_t>(hooks.docked && !hooks.docked() ? 0 : 1); }); // GetOperationMode
        s->On(6, [this](Context& c) { c.Push<uint32_t>(hooks.performance_mode ? hooks.performance_mode() : 1); });
        s->On(8, [](Context& c) { c.Push<uint8_t>(0); });  // GetBootMode: normal
        s->On(9, [](Context& c) { c.Push<uint8_t>(1); });  // GetCurrentFocusState: in focus
        s->Ok(10);                                          // RequestToAcquireSleepLock
        s->Ok(11);                                          // ReleaseSleepLock
        s->On(50, [](Context& c) { c.Push<uint8_t>(0); }); // IsVrModeEnabled
        s->Ok(51);                                          // SetVrModeEnabled
        s->On(55, [](Context& c) { c.Push<uint8_t>(0); }); // IsInControllerFirmwareUpdateSection
        s->On(60, [this](Context& c) {                      // GetDefaultDisplayResolution
            const bool d = !hooks.docked || hooks.docked();
            c.Push<int32_t>(d ? 1920 : 1280);
            c.Push<int32_t>(d ? 1080 : 720);
        });
        s->On(200, [](Context& c) { c.Push<uint32_t>(0); }); // GetOperationModeSystemInfo
        return s;
    }

    std::shared_ptr<Service> SelfController() {
        auto s = std::make_shared<Service>("ISelfController");
        s->On(1, [this](Context&) { if (hooks.exit_locked) hooks.exit_locked(true); });  // LockExit
        s->On(2, [this](Context&) { if (hooks.exit_locked) hooks.exit_locked(false); }); // UnlockExit
        s->On(9, [this](Context& c) { // GetLibraryAppletLaunchableEvent: applets can always be launched
            if (!launchable) {
                launchable = std::make_shared<Event>(kernel, "library applet launchable");
                launchable->Signal();
            }
            c.PushCopyObject(launchable);
        });
        s->Ok(3);  // EnterFatalSection
        s->Ok(4);  // LeaveFatalSection
        s->Ok(10); // SetScreenShotPermission
        s->On(11, [this](Context& c) { // SetOperationModeChangedNotification
            std::scoped_lock lk{mutex};
            operation_mode_notify = c.Pop<uint8_t>() != 0;
        });
        s->On(12, [this](Context& c) { // SetPerformanceModeChangedNotification
            std::scoped_lock lk{mutex};
            performance_mode_notify = c.Pop<uint8_t>() != 0;
        });
        s->On(13, [this](Context& c) { // SetFocusHandlingMode(notify, background, suspend)
            std::scoped_lock lk{mutex};
            focus_notify = c.Pop<uint8_t>() != 0;
            UpdateEventLocked();
        });
        s->On(14, [this](Context& c) { // SetRestartMessageEnabled
            std::scoped_lock lk{mutex};
            resume_notify = c.Pop<uint8_t>() != 0;
        });
        s->Ok(15); // SetScreenShotAppletIdentityInfo
        s->Ok(16); // SetOutOfFocusSuspendingEnabled
        s->Ok(19); // SetAlbumImageOrientation
        s->On(40, [this](Context& c) { // CreateManagedDisplayLayer
            uint64_t id = 0;
            if (!hooks.create_layer || !hooks.create_layer(&id)) return c.SetResult(114 | (6u << 9)); // vi: operation failed
            c.Push<uint64_t>(id);
        });
        s->On(44, [this](Context& c) { // CreateManagedDisplaySeparableLayer: one layer (as the emulator did)
            uint64_t id = 0;
            if (!hooks.create_layer || !hooks.create_layer(&id)) return c.SetResult(114 | (6u << 9));
            c.Push<uint64_t>(id);
            c.Push<uint64_t>(0);
        });
        s->Ok(50); // SetHandlesRequestToDisplay
        s->Ok(51); // ApproveToDisplay
        s->Ok(62); // SetIdleTimeDetectionExtension
        s->On(63, [](Context& c) { c.Push<uint32_t>(0); }); // GetIdleTimeDetectionExtension
        s->Ok(65); // ReportUserIsActive
        s->Ok(68); // SetAutoSleepDisabled
        s->On(69, [](Context& c) { c.Push<uint8_t>(0); }); // IsAutoSleepDisabled
        s->On(90, [](Context& c) { c.Push<uint64_t>(0); }); // GetAccumulatedSuspendedTickValue
        s->Ok(100); // SetAlbumImageTakenNotificationEnabled
        return s;
    }

    std::shared_ptr<Service> WindowController() {
        auto s = std::make_shared<Service>("IWindowController");
        s->On(1, [this](Context& c) { c.Push<uint64_t>(hooks.aruid); }); // GetAppletResourceUserId
        s->On(2, [](Context& c) { c.Push<uint64_t>(0); });               // GetAppletResourceUserIdOfCallerApplet
        s->Ok(10);                                                       // AcquireForegroundRights
        s->Ok(11);                                                       // ReleaseForegroundRights
        s->Ok(12);                                                       // RejectToChangeIntoBackground
        return s;
    }

    static std::shared_ptr<Service> AudioController() {
        auto s = std::make_shared<Service>("IAudioController");
        auto volume = std::make_shared<float>(1.0f);
        s->On(0, [volume](Context& c) { *volume = c.Pop<float>(); });            // SetExpectedMasterVolume(main, library)
        s->On(1, [volume](Context& c) { c.Push<float>(*volume); });              // GetMainAppletExpectedMasterVolume
        s->On(2, [](Context& c) { c.Push<float>(1.0f); });                       // GetLibraryAppletExpectedMasterVolume
        s->Ok(3);                                                                // ChangeMainAppletMasterVolume
        s->Ok(4);                                                                // SetTransparentVolumeRate
        return s;
    }

    std::shared_ptr<Service> ApplicationFunctions() {
        auto s = std::make_shared<Service>("IApplicationFunctions");
        s->On(1, [this](Context& c) { // PopLaunchParameter(kind)
            const auto kind = c.Pop<uint32_t>();
            std::scoped_lock lk{mutex};
            if (kind != 2 || preselected_popped || hooks.preselected_user.empty()) return c.SetResult(ResultNoDataInChannel);
            preselected_popped = true;
            c.PushInterface(std::make_shared<Storage>(hooks.preselected_user));
        });
        s->On(21, [this](Context& c) { c.Push<uint64_t>(hooks.desired_language); }); // GetDesiredLanguage
        s->On(22, [this](Context& c) { // SetTerminateResult: the game is stopping with this result (logged by the engine)
            const auto r = c.Pop<uint32_t>();
            if (hooks.terminate_result) hooks.terminate_result(r);
        });
        s->On(23, [this](Context& c) { c.Push(hooks.display_version); });            // GetDisplayVersion
        s->Ok(30);                                                                    // BeginBlockingHomeButtonShortAndLongPressed
        s->Ok(31);
        s->Ok(32);
        s->Ok(33);
        s->On(40, [](Context& c) { c.Push<uint8_t>(1); });                      // NotifyRunning: became running
        s->On(50, [](Context& c) { c.Push(std::array<uint8_t, 16>{}); });       // GetPseudoDeviceId
        s->Ok(60);                                                              // SetMediaPlaybackStateForApplication
        s->On(65, [](Context& c) { c.Push<uint8_t>(0); });                      // IsGamePlayRecordingSupported
        s->Ok(66);                                                              // InitializeGamePlayRecording
        s->Ok(67);                                                              // SetGamePlayRecordingState
        s->Ok(90);                                                              // EnableApplicationCrashReport
        s->Ok(100);
        s->Ok(101);
        s->Ok(102);
        s->Ok(121); // ClearUserChannel
        s->On(123, [](Context& c) { c.Push<int32_t>(0); }); // GetPreviousProgramIndex
        return s;
    }

    /// One library applet run: storage channels in and out, events, finished at Start.
    struct LibraryApplet {
        uint32_t id = 0;
        std::deque<std::shared_ptr<Storage>> in, out;
        bool completed = false;
        std::shared_ptr<Event> state_changed, out_data;
    };

    std::shared_ptr<Service> LibraryAppletCreator() {
        auto s = std::make_shared<Service>("ILibraryAppletCreator");
        auto create = [this](Context& c) { // CreateLibraryApplet(applet id, mode)
            auto la = std::make_shared<LibraryApplet>();
            la->id = c.Pop<uint32_t>();
            la->state_changed = std::make_shared<Event>(kernel, "library applet state");
            la->out_data = std::make_shared<Event>(kernel, "library applet out data");
            c.PushInterface(Accessor(la));
        };
        s->On(0, create);
        s->On(3, create); // CreateLibraryAppletEx
        s->On(10, [](Context& c) { // CreateStorage(size)
            const auto size = c.Pop<int64_t>();
            if (size <= 0 || size > (64 << 20)) return c.SetResult(128 | (503u << 9));
            c.PushInterface(std::make_shared<Storage>(std::vector<uint8_t>(static_cast<size_t>(size))));
        });
        return s;
    }

    std::shared_ptr<Service> Accessor(std::shared_ptr<LibraryApplet> la) {
        auto s = std::make_shared<Service>("ILibraryAppletAccessor");
        s->On(0, [la](Context& c) { c.PushCopyObject(la->state_changed); }); // GetAppletStateChangedEvent
        s->On(1, [la](Context& c) { c.Push<uint8_t>(la->completed); });       // IsCompleted
        s->On(10, [this, la](Context& c) { Run(*la); (void)c; });             // Start
        s->On(20, [la](Context&) {                                             // RequestExit
            la->completed = true;
            la->state_changed->Signal();
        });
        s->On(25, [la](Context&) { // Terminate
            la->completed = true;
            la->state_changed->Signal();
        });
        s->Ok(30); // GetResult: success
        s->Ok(50); // SetOutOfFocusApplicationSuspendingEnabled
        s->Ok(60); // PresetLibraryAppletGpuTimeSliceZero
        s->On(100, [la](Context& c) { // PushInData(storage)
            auto obj = c.InputObject(0);
            if (!obj || obj->name != "IStorage") return c.SetResult(128 | (503u << 9));
            la->in.push_back(std::static_pointer_cast<Storage>(obj));
        });
        auto pop = [this, la](Context& c) { // PopOutData / PopInteractiveOutData
            {
                // The caller is back in front: it gets a "resume" message when it asked for those (as the console does).
                std::scoped_lock lk{mutex};
                if (resume_notify) resume_pending = true;
                UpdateEventLocked();
            }
            if (la->out.empty()) return c.SetResult(ResultNoDataInChannel);
            auto st = la->out.front();
            la->out.pop_front();
            if (la->out.empty()) la->out_data->Clear();
            c.PushInterface(st);
        };
        s->On(101, pop);
        s->On(103, [](Context&) {}); // PushInteractiveInData: nothing reads it
        s->On(104, [](Context& c) { c.SetResult(ResultNoDataInChannel); });
        s->On(105, [la](Context& c) { c.PushCopyObject(la->out_data); }); // GetPopOutDataEvent
        s->On(106, [this](Context& c) { c.PushCopyObject(std::make_shared<Event>(kernel, "interactive out")); });
        s->On(120, [la](Context& c) { // GetLibraryAppletInfo
            c.Push<uint32_t>(la->id);
            c.Push<uint32_t>(0);
        });
        return s;
    }

    /// Runs a library applet at once (the PC game shows no system applet screens).
    void Run(LibraryApplet& la) {
        constexpr uint32_t Controller = 0x0C;
        if (la.id == Controller) {
            // In: common arguments, ControllerSupportArgPrivate (0x14 bytes: mode at 10, allowed styles at 12), then the user
            // argument (header: min players, max players, ..., single mode at 5). Other modes (firmware update, strap guide)
            // finish with the same result.
            AppletHooks::ControllerArgs args;
            if (hooks.log) {
                std::string sizes;
                for (const auto& st : la.in) sizes += std::to_string(st->data.size()) + " ";
                hooks.log("controller applet input storages: " + sizes);
            }
            if (la.in.size() >= 2 && la.in[1]->data.size() >= 0x14) std::memcpy(&args.style_set, la.in[1]->data.data() + 12, 4);
            if (la.in.size() >= 3 && la.in[2]->data.size() >= 7) {
                args.min_players = static_cast<int8_t>(la.in[2]->data[0]);
                args.max_players = static_cast<int8_t>(la.in[2]->data[1]);
                args.single = la.in[2]->data[5] != 0;
            }
            AppletHooks::ControllerResult r{1, 0};
            if (hooks.controller_applet) r = hooks.controller_applet(args);
            struct {
                int8_t player_count;
                uint8_t pad[3];
                uint32_t selected_id;
                uint32_t result;
            } info{r.player_count, {}, r.selected_id, 0};
            std::vector<uint8_t> data(sizeof(info));
            std::memcpy(data.data(), &info, sizeof(info));
            la.out.push_back(std::make_shared<Storage>(std::move(data)));
            la.out_data->Signal();
        }
        constexpr uint32_t MiiEdit = 0x12;
        if (la.id == MiiEdit && hooks.mii_edit) {
            // Without an answer the game gets "no data" (2128-0002) and stops: a new save shows "Select a Mii" with only
            // "Create a Mii" to pick when the Mii database is empty.
            la.out.push_back(std::make_shared<Storage>(hooks.mii_edit(la.in.empty() ? std::vector<uint8_t>{} : la.in[0]->data)));
            la.out_data->Signal();
        }
        if (la.id == 0x13 || la.id == 0x14 || la.id == 0x17 || la.id == 0x18 || la.id == 0x19 || la.id == 0x35) RunWeb(la);
        la.completed = true;
        la.state_changed->Signal();
    }

    void RunWeb(LibraryApplet& la) {
        uint32_t library_version = 0;
        if (!la.in.empty() && la.in[0]->data.size() >= 12) std::memcpy(&library_version, la.in[0]->data.data() + 8, 4);
        if (la.in.size() < 2 || la.in[1]->data.size() < 8) return;
        const std::vector<uint8_t>& arg = la.in[1]->data;
        AppletHooks::WebRequest req;
        uint16_t entries = 0;
        std::memcpy(&entries, arg.data(), 2);
        std::memcpy(&req.shim_kind, arg.data() + 4, 4);
        std::map<uint16_t, std::vector<uint8_t>> tlv;
        size_t at = 8;
        for (uint16_t i = 0; i < entries && at + 8 <= arg.size(); ++i) {
            uint16_t type = 0, size = 0;
            std::memcpy(&type, arg.data() + at, 2);
            std::memcpy(&size, arg.data() + at + 2, 2);
            at += 8;
            if (at + size > arg.size()) break;
            tlv[type].assign(arg.begin() + static_cast<std::ptrdiff_t>(at), arg.begin() + static_cast<std::ptrdiff_t>(at + size));
            at += size;
        }
        auto str = [&](uint16_t t) {
            const auto it = tlv.find(t);
            return it == tlv.end() ? std::string{} : std::string(reinterpret_cast<const char*>(it->second.data()), strnlen(reinterpret_cast<const char*>(it->second.data()), it->second.size()));
        };
        auto raw = [&](uint16_t t, auto& v) {
            if (const auto it = tlv.find(t); it != tlv.end()) std::memcpy(&v, it->second.data(), std::min(sizeof(v), it->second.size()));
        };
        req.url = str(0x1);
        req.document_path = str(0x6);
        raw(0x7, req.document_kind);
        raw(req.document_kind == 3 ? 0x8 : 0x5, req.title_id);
        std::pair<uint32_t, std::string> result{0, req.shim_kind == 5 ? req.url : req.document_path};
        if ((req.shim_kind == 3 || req.shim_kind == 5) && hooks.web_applet) result = hooks.web_applet(req);
        const bool tlv_output = (req.shim_kind == 4 && library_version >= 0x30000) || (req.shim_kind == 5 && library_version >= 0x80000) ||
                                req.shim_kind == 8;
        std::vector<uint8_t> out;
        if (tlv_output) {
            out.assign(0x2000, 0);
            size_t o = 8;
            uint16_t count = 0;
            auto put = [&](uint16_t type, const void* data, size_t size) {
                const uint16_t sz = static_cast<uint16_t>(size);
                std::memcpy(out.data() + o, &type, 2);
                std::memcpy(out.data() + o + 2, &sz, 2);
                o += 8;
                std::memcpy(out.data() + o, data, size);
                o = (o + size + 7) & ~size_t{7};
                ++count;
            };
            put(1, &result.first, 4);
            put(2, result.second.c_str(), result.second.size() + 1);
            const uint64_t len = result.second.size();
            put(3, &len, 8);
            std::memcpy(out.data(), &count, 2);
            std::memcpy(out.data() + 4, &req.shim_kind, 4);
        } else {
            out.assign(0x1010, 0); // WebCommonReturnValue
            std::memcpy(out.data(), &result.first, 4);
            std::memcpy(out.data() + 8, result.second.data(), std::min<size_t>(result.second.size(), 0x1000));
            const uint64_t len = result.second.size();
            std::memcpy(out.data() + 0x1008, &len, 8);
        }
        la.out.push_back(std::make_shared<Storage>(std::move(out)));
        la.out_data->Signal();
    }

    uint32_t PopMessageLocked() {
        if (resume_pending) {
            resume_pending = false;
            return Resume;
        }
        if (exit_requested != exit_acknowledged) {
            exit_acknowledged = exit_requested;
            return Exit;
        }
        if (focus_notify && focus_changed) {
            focus_changed = false;
            return FocusStateChanged;
        }
        if (operation_mode_changed) {
            operation_mode_changed = false;
            return OperationModeChanged;
        }
        if (performance_mode_changed) {
            performance_mode_changed = false;
            return PerformanceModeChanged;
        }
        return 0;
    }
    void UpdateEventLocked() {
        const bool pending = resume_pending || (exit_requested != exit_acknowledged) || (focus_notify && focus_changed) || operation_mode_changed ||
                             performance_mode_changed;
        if (pending) message_event->Signal();
        else message_event->Clear();
    }

    NativeKernel& kernel;
    AppletHooks hooks;
    std::shared_ptr<Event> message_event, launchable;
    std::mutex mutex;
    // Notifications are on until the game turns them off; the focus state message is waiting when the game starts.
    bool focus_notify = true, focus_changed = true;
    bool operation_mode_notify = true, operation_mode_changed = false;
    bool performance_mode_notify = true, performance_mode_changed = false;
    bool exit_requested = false, exit_acknowledged = false;
    bool preselected_popped = false;
    bool resume_notify = false, resume_pending = false;
};

} // namespace KartRuntime::Services
