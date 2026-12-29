#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <filesystem>

// Keep the GUI in CodeMate.exe so the taskbar, window and shortcut share an icon.
int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int) {
    HANDLE instance = CreateMutexW(nullptr, FALSE, L"Local\\CodeMate.Desktop");
    if (instance && GetLastError() == ERROR_ALREADY_EXISTS) {
        HWND window = FindWindowW(nullptr, L"CodeMate · 笔试截图解题");
        if (window) {
            if (IsIconic(window)) ShowWindow(window, SW_RESTORE);
            SetForegroundWindow(window);
        }
        return 0;
    }
    wchar_t exe[32768], local[32768];
    GetModuleFileNameW(nullptr, exe, ARRAYSIZE(exe));
    GetEnvironmentVariableW(L"LOCALAPPDATA", local, ARRAYSIZE(local));
    auto root = std::filesystem::path(exe).parent_path();
    auto runtime = root / L"runtime";
    auto data = std::filesystem::path(local) / L"CodeMate" / L"data";
    SetEnvironmentVariableW(L"PYTHONPATH", nullptr);
    SetEnvironmentVariableW(L"PYTHONHOME", runtime.c_str());
    SetEnvironmentVariableW(L"PYTHONNOUSERSITE", L"1");
    SetEnvironmentVariableW(L"PYTHONDONTWRITEBYTECODE", L"1");
    SetEnvironmentVariableW(L"CODEMATE_DATA_DIR", data.c_str());

    auto python = LoadLibraryExW((runtime / L"python312.dll").c_str(), nullptr,
                                 LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    using PythonMain = int (*)(int, char **);
    auto run = python ? reinterpret_cast<PythonMain>(GetProcAddress(python, "Py_BytesMain")) : nullptr;
    char name[] = "CodeMate.exe", flag[] = "-m", module[] = "codemate_client";
    char localServer[] = "--local-server", app[] = "--app";
    char *args[] = {name, flag, module, localServer, app, nullptr};
    if (!run || !SetCurrentDirectoryW((root / L"client").c_str()) || run(5, args) != 0) {
        MessageBoxW(nullptr, L"启动失败。请重新安装 CodeMate 或检查安装目录是否完整。",
                    L"CodeMate", MB_ICONERROR);
        return 1;
    }
    return 0;
}
