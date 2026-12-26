// 狼迹 · 只狼首领阵亡记录 Mod（xinput1_3.dll 代理，只读）
//
// 原理：
//   - 以 xinput1_3.dll 代理的形式被 sekiro.exe 加载，转发所有 XInput 导出到系统真正的 DLL
//   - 后台线程每 120ms 只读地查看游戏内存（Sekiro 1.06 / 1.6.0.0，Steam 版）：
//       * MenuMan + 0x2E10：3 个首领血条槽位（+4 != -1 表示正在显示）
//       * GameDataMan + 0xC0：最近交战的头目实体 id
//       * GameDataMan + 0x90：本角色累计阵亡次数
//       * EventFlagMan + 0x220：0 = 现实世界，1 = 再战/连战（残留记忆）
//   - 把「首领血条出现 / 切换 / 消失」「真正阵亡（含被哪个头目打死）」追加写入
//     %LOCALAPPDATA%\WolfAtlas\tracker.log，由「狼迹」读取并展示每位首领的阵亡次数
//
// 不写入游戏内存、不改存档；任何读取失败都静默跳过，不会崩溃。
// 偏移来源：SekiroTool (MIT) Offsets.cs / Tihvert sekiro-coop game.rs & bosses.rs（1.06），
//           阵亡计数偏移参考 rjansen/deathcounter (Sekiro Offsets64 = 0x3D5AAC0, 0x90)。

#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0600
#include <windows.h>
#include <stdint.h>
#include <stdio.h>
#include <stdarg.h>
#include <string.h>

/* ---- Sekiro 1.06 (1.6.0.0) 静态 RVA ---- */
#define RVA_GAME_DATA_MAN   0x03D5AAC0ULL
#define RVA_MENU_MAN        0x03D67408ULL
#define RVA_EVENT_FLAG_MAN  0x03D55FE8ULL

/* ---- 结构内偏移 ---- */
#define GDM_DEATHS          0x90    /* 内存中的累计阵亡计数 (uint32) */
#define GDM_DEATHS_SAVEFMT  0x100   /* 存档布局里的阵亡计数，仅写入 DIAG 供核对 */
#define GDM_LAST_BOSS       0xC0    /* 最近交战的头目实体 id (int32) */
#define MENU_BOSS_SLOTS     0x2E10  /* 3 个首领血条槽位 */
#define MENU_BOSS_SLOT_SIZE 0xA8
#define MENU_BOSS_SLOT_N    3
#define EFM_BANK            0x220   /* 0 现实世界；非 0 = 再战/连战 */

#define POLL_MS             120
#define RECENT_WINDOW_MS    12000   /* 血条消失后多久内阵亡仍算在这个头目头上 */
#define DEATHS_SANE_MAX     100000u /* 超过此值视为无效读数 */

/* ------------------------------------------------------------------ */
/* 安全读取                                                            */
/* ------------------------------------------------------------------ */

static int mem_read(uintptr_t addr, void *out, size_t size)
{
    SIZE_T got = 0;
    if (addr < 0x10000)
        return 0;
    if (!ReadProcessMemory(GetCurrentProcess(), (LPCVOID)addr, out, size, &got))
        return 0;
    return got == size;
}

static int rd_u32(uintptr_t addr, uint32_t *out)
{
    return mem_read(addr, out, sizeof(*out));
}

static int rd_i32(uintptr_t addr, int32_t *out)
{
    return mem_read(addr, out, sizeof(*out));
}

static int rd_ptr(uintptr_t addr, uintptr_t *out)
{
    uintptr_t v = 0;
    if (!mem_read(addr, &v, sizeof(v)) || v < 0x10000)
        return 0;
    *out = v;
    return 1;
}

/* ------------------------------------------------------------------ */
/* 日志                                                                */
/* ------------------------------------------------------------------ */

static CRITICAL_SECTION g_log_lock;
static wchar_t g_log_path[MAX_PATH];
static int g_log_ready = 0;

static int build_log_path(void)
{
    wchar_t dir[MAX_PATH];
    wchar_t tmpdir[MAX_PATH];
    DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", dir, MAX_PATH);
    if (n == 0 || n >= MAX_PATH - 32) {
        DWORD t = GetTempPathW(MAX_PATH, tmpdir);
        if (t == 0 || t >= MAX_PATH - 32)
            return 0;
        _snwprintf(dir, MAX_PATH, L"%ls", tmpdir);
    }
    _snwprintf(tmpdir, MAX_PATH, L"%ls\\WolfAtlas", dir);
    CreateDirectoryW(tmpdir, NULL); /* 已存在则忽略 */
    _snwprintf(g_log_path, MAX_PATH, L"%ls\\tracker.log", tmpdir);
    return 1;
}

static void log_line(const char *fmt, ...)
{
    if (!g_log_ready)
        return;

    SYSTEMTIME st;
    GetLocalTime(&st);

    char line[1024];
    int head = _snprintf(line, sizeof(line) - 2,
                         "%04u-%02u-%02uT%02u:%02u:%02u.%03u ",
                         st.wYear, st.wMonth, st.wDay,
                         st.wHour, st.wMinute, st.wSecond, st.wMilliseconds);
    if (head < 0)
        head = 0;
    if (head > (int)sizeof(line) - 2)
        head = (int)sizeof(line) - 2;

    va_list ap;
    va_start(ap, fmt);
    int body = _vsnprintf(line + head, sizeof(line) - head - 2, fmt, ap);
    va_end(ap);
    if (body < 0)
        body = 0;
    int total = head + body;
    if (total > (int)sizeof(line) - 2)
        total = (int)sizeof(line) - 2;
    line[total++] = '\n';
    line[total] = '\0';

    EnterCriticalSection(&g_log_lock);
    HANDLE h = CreateFileW(g_log_path, FILE_APPEND_DATA,
                           FILE_SHARE_READ | FILE_SHARE_WRITE, NULL,
                           OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h != INVALID_HANDLE_VALUE) {
        SetFilePointer(h, 0, NULL, FILE_END);
        DWORD written = 0;
        WriteFile(h, line, (DWORD)total, &written, NULL);
        CloseHandle(h);
    }
    LeaveCriticalSection(&g_log_lock);
}

/* ------------------------------------------------------------------ */
/* 记录线程                                                            */
/* ------------------------------------------------------------------ */

static DWORD WINAPI tracker_thread(LPVOID param)
{
    (void)param;
    Sleep(2500); /* 等游戏完成早期初始化 */

    uintptr_t base = (uintptr_t)GetModuleHandleW(NULL);
    log_line("# WolfAtlas Tracker 1.0 | sekiro 1.06 (1.6.0.0) | format 1");
    log_line("INIT pid=%lu base=0x%llx", (unsigned long)GetCurrentProcessId(),
             (unsigned long long)base);

    int deaths_valid = 0;
    uint32_t prev_deaths = 0;
    int gauge_on = 0;
    int32_t cur_entity = 0, cur_name = 0;
    int32_t last_entity = 0, last_name = 0;
    ULONGLONG last_off_tick = 0;
    int diag_done = 0;
    ULONGLONG last_wait_log = 0, last_hb = 0;
    ULONGLONG start_tick = GetTickCount64();

    for (;;) {
        Sleep(POLL_MS);
        if (base == 0)
            base = (uintptr_t)GetModuleHandleW(NULL);
        if (base == 0)
            continue;

        uintptr_t gdm = 0, menu = 0, efm = 0;
        int has_gdm = rd_ptr(base + RVA_GAME_DATA_MAN, &gdm);
        int has_menu = rd_ptr(base + RVA_MENU_MAN, &menu);

        int remnant = 0;
        if (rd_ptr(base + RVA_EVENT_FLAG_MAN, &efm)) {
            uint32_t bank = 0;
            if (rd_u32(efm + EFM_BANK, &bank))
                remnant = (bank != 0);
        }

        /* 首领血条是否在显示 + 名称 id */
        int now_gauge = 0;
        int32_t name_id = -1;
        if (has_menu) {
            int s;
            for (s = 0; s < MENU_BOSS_SLOT_N; s++) {
                uintptr_t slot = menu + MENU_BOSS_SLOTS +
                                 (uintptr_t)MENU_BOSS_SLOT_SIZE * (uintptr_t)s;
                int32_t handle = -1;
                if (rd_i32(slot + 4, &handle) && handle != -1) {
                    int32_t nm = -1;
                    rd_i32(slot, &nm);
                    now_gauge = 1;
                    name_id = nm;
                    break;
                }
            }
        }

        /* 最近交战的头目实体 */
        int32_t entity = -1;
        if (has_gdm)
            rd_i32(gdm + GDM_LAST_BOSS, &entity);

        /* 累计阵亡（内存） */
        uint32_t deaths = 0;
        int d_ok = 0;
        if (has_gdm && rd_u32(gdm + GDM_DEATHS, &deaths)) {
            if (deaths == 0xFFFFFFFFu)
                deaths = 0;
            if (deaths < DEATHS_SANE_MAX)
                d_ok = 1;
        }

        /* 启动后的诊断行，帮助核对偏移是否读对 */
        char dbuf[24];
        if (d_ok)
            _snprintf(dbuf, sizeof(dbuf), "%lu", (unsigned long)deaths);
        else
            strcpy(dbuf, "-");

        if (!diag_done && has_gdm) {
            uint32_t d100 = 0;
            rd_u32(gdm + GDM_DEATHS_SAVEFMT, &d100);
            log_line("DIAG gdm=0x%llx menu=%s deaths90=%s alt100=%lu lastboss=%ld gauge=%d",
                     (unsigned long long)gdm, has_menu ? "ok" : "null",
                     dbuf, (unsigned long)d100,
                     (long)entity, now_gauge);
            diag_done = 1;
        }
        if (!has_gdm && !diag_done) {
            ULONGLONG now = GetTickCount64();
            if (now - last_wait_log >= 20000) {
                last_wait_log = now;
                log_line("WAIT gamedataman=null menu=%s elapsed=%llums",
                         has_menu ? "ok" : "null",
                         (unsigned long long)(now - start_tick));
            }
        }

        /* 血条状态机 */
        if (now_gauge && entity > 0) {
            if (!gauge_on) {
                gauge_on = 1;
                cur_entity = entity;
                cur_name = name_id;
                log_line("GAUGE ON entity=%ld name=%ld remnant=%d deaths=%s",
                         (long)cur_entity, (long)cur_name, remnant, dbuf);
            } else if (entity != cur_entity) {
                log_line("GAUGE SWITCH from=%ld to=%ld name=%ld remnant=%d",
                         (long)cur_entity, (long)entity, (long)name_id, remnant);
                cur_entity = entity;
                cur_name = name_id;
            } else if (name_id != cur_name) {
                cur_name = name_id;
            }
        } else if (!now_gauge && gauge_on) {
            gauge_on = 0;
            last_entity = cur_entity;
            last_name = cur_name;
            last_off_tick = GetTickCount64();
            log_line("GAUGE OFF entity=%ld name=%ld remnant=%d deaths=%s",
                     (long)cur_entity, (long)cur_name, remnant, dbuf);
        }

        /* 阵亡计数变化 */
        if (d_ok) {
            if (!deaths_valid) {
                deaths_valid = 1;
                prev_deaths = deaths;
                log_line("SYNC deaths=%lu reason=first", (unsigned long)deaths);
            } else if (deaths == prev_deaths + 1u) {
                prev_deaths = deaths;
                int32_t ent = 0;
                const char *via = "none";
                ULONGLONG now = GetTickCount64();
                if (gauge_on && cur_entity > 0) {
                    ent = cur_entity;
                    via = "gauge";
                } else if (last_entity > 0 && now - last_off_tick <= RECENT_WINDOW_MS) {
                    ent = last_entity;
                    via = "recent";
                }
                log_line("DEATH entity=%ld name=%ld deaths=%lu remnant=%d via=%s",
                         (long)ent, (long)(ent == cur_entity ? cur_name : last_name),
                         (unsigned long)deaths, remnant, via);
            } else if (deaths != prev_deaths) {
                log_line("SYNC deaths=%lu prev=%lu reason=jump",
                         (unsigned long)deaths, (unsigned long)prev_deaths);
                prev_deaths = deaths;
            }
        }

        /* 心跳（5 分钟一次，便于确认 Mod 仍在工作） */
        ULONGLONG now = GetTickCount64();
        if (diag_done && now - last_hb >= 300000) {
            last_hb = now;
            log_line("HB deaths=%s gauge=%d entity=%ld remnant=%d",
                     dbuf, gauge_on, (long)(gauge_on ? cur_entity : 0), remnant);
        }
    }
    return 0;
}

/* ------------------------------------------------------------------ */
/* XInput 代理：全部转发给系统真正的 xinput1_3.dll                      */
/* ------------------------------------------------------------------ */

static HMODULE g_real = NULL;
static LONG g_real_state = 0;

static HMODULE real_xinput(void)
{
    if (g_real)
        return g_real;
    if (InterlockedCompareExchange(&g_real_state, 1, 0) == 0) {
        wchar_t path[MAX_PATH];
        UINT n = GetSystemDirectoryW(path, MAX_PATH);
        if (n > 0 && n + 24 < MAX_PATH) {
            wcscat(path, L"\\xinput1_3.dll");
            g_real = LoadLibraryW(path);
        }
        if (!g_real)
            g_real = LoadLibraryW(L"C:\\Windows\\System32\\xinput1_3.dll");
        InterlockedExchange(&g_real_state, 2);
    } else {
        while (g_real_state != 2)
            Sleep(1);
    }
    return g_real;
}

/* 统一按 4 个 64 位槽位转发，保证参数落在正确的寄存器/栈位置（RCX/RDX/R8/R9），
   指针不会被截断；每个导出按真实签名把实参放到对应槽位。 */
typedef DWORD (WINAPI *xifn_t)(ULONG_PTR, ULONG_PTR, ULONG_PTR, ULONG_PTR);
typedef void  (WINAPI *xienable_t)(ULONG_PTR);

static FARPROC real_proc(const char *name)
{
    HMODULE m = real_xinput();
    if (!m)
        return NULL;
    return GetProcAddress(m, name);
}

static DWORD call_real(const char *name, ULONG_PTR a1, ULONG_PTR a2, ULONG_PTR a3, ULONG_PTR a4)
{
    xifn_t fn = (xifn_t)(void *)real_proc(name);
    if (!fn)
        return 1167u; /* ERROR_DEVICE_NOT_CONNECTED */
    return fn(a1, a2, a3, a4);
}

static DWORD call_ordinal(int ord, ULONG_PTR a1, ULONG_PTR a2, ULONG_PTR a3, ULONG_PTR a4)
{
    HMODULE m = real_xinput();
    if (!m)
        return 1167u;
    xifn_t fn = (xifn_t)(void *)GetProcAddress(m, (LPCSTR)(uintptr_t)ord);
    if (!fn)
        return 1167u;
    return fn(a1, a2, a3, a4);
}

void WINAPI XInputEnable(BOOL enable)
{
    xienable_t fn = (xienable_t)(void *)real_proc("XInputEnable");
    if (fn)
        fn((ULONG_PTR)enable);
}

DWORD WINAPI XInputGetState(DWORD dwUserIndex, void *pState)
{
    return call_real("XInputGetState", (ULONG_PTR)dwUserIndex, (ULONG_PTR)pState, 0, 0);
}

DWORD WINAPI XInputSetState(DWORD dwUserIndex, void *pVibration)
{
    return call_real("XInputSetState", (ULONG_PTR)dwUserIndex, (ULONG_PTR)pVibration, 0, 0);
}

DWORD WINAPI XInputGetCapabilities(DWORD dwUserIndex, DWORD dwFlags, void *pCapabilities)
{
    return call_real("XInputGetCapabilities", (ULONG_PTR)dwUserIndex, (ULONG_PTR)dwFlags,
                     (ULONG_PTR)pCapabilities, 0);
}

DWORD WINAPI XInputGetBatteryInformation(DWORD dwUserIndex, BYTE devType, void *pBatteryInformation)
{
    return call_real("XInputGetBatteryInformation", (ULONG_PTR)dwUserIndex, (ULONG_PTR)devType,
                     (ULONG_PTR)pBatteryInformation, 0);
}

DWORD WINAPI XInputGetKeystroke(DWORD dwUserIndex, DWORD dwReserved, void *pKeystroke)
{
    return call_real("XInputGetKeystroke", (ULONG_PTR)dwUserIndex, (ULONG_PTR)dwReserved,
                     (ULONG_PTR)pKeystroke, 0);
}

DWORD WINAPI XInputGetDSoundAudioDeviceGuids(DWORD dwUserIndex, void *pDSoundRenderGuid, void *pDSoundCaptureGuid)
{
    return call_real("XInputGetDSoundAudioDeviceGuids", (ULONG_PTR)dwUserIndex,
                     (ULONG_PTR)pDSoundRenderGuid, (ULONG_PTR)pDSoundCaptureGuid, 0);
}

/* 隐藏导出（按序号 100..103）：与系统 DLL 一致 */
DWORD WINAPI XInputGetStateEx(DWORD dwUserIndex, void *pState)
{
    return call_ordinal(100, (ULONG_PTR)dwUserIndex, (ULONG_PTR)pState, 0, 0);
}

DWORD WINAPI XInputWaitForGuideButton(DWORD dwUserIndex, DWORD dwFlag, void *pVoid)
{
    return call_ordinal(101, (ULONG_PTR)dwUserIndex, (ULONG_PTR)dwFlag, (ULONG_PTR)pVoid, 0);
}

DWORD WINAPI XInputCancelGuideButton(DWORD dwUserIndex)
{
    return call_ordinal(102, (ULONG_PTR)dwUserIndex, 0, 0, 0);
}

DWORD WINAPI XInputPowerOffController(DWORD dwUserIndex)
{
    return call_ordinal(103, (ULONG_PTR)dwUserIndex, 0, 0, 0);
}

DWORD WINAPI XInputGetBaseBusInformation(DWORD dwUserIndex, void *pInfo)
{
    return call_ordinal(104, (ULONG_PTR)dwUserIndex, (ULONG_PTR)pInfo, 0, 0);
}

/* ------------------------------------------------------------------ */
/* 入口                                                                */
/* ------------------------------------------------------------------ */

BOOL WINAPI DllMain(HINSTANCE hinst, DWORD reason, LPVOID reserved)
{
    (void)reserved;
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(hinst);
        InitializeCriticalSection(&g_log_lock);
        if (build_log_path()) {
            g_log_ready = 1;
            HANDLE t = CreateThread(NULL, 0, tracker_thread, NULL, 0, NULL);
            if (t)
                CloseHandle(t);
        }
    }
    return TRUE;
}
