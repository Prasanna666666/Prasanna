/* Candidate only: trusted bundled Python, no document input before its own OS qualification. */
#include <Python.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define STRINGIFY_INNER(number) #number
#define STRINGIFY(number) STRINGIFY_INNER(number)
#define PYTHON_DIR "python" STRINGIFY(PY_MAJOR_VERSION) "." STRINGIFY(PY_MINOR_VERSION)

/* Fixed diagnostic statuses; no path, exception text or user data crosses the boundary. */
enum {
    BOOT_ARGUMENTS = 31,
    BOOT_BUNDLE = 32,
    BOOT_TEMP = 33,
    BOOT_PYTHON = 34,
    BOOT_IMPORT_PATH = 35,
};

static int remove_tail(char *path, const char *component) {
    char *slash = strrchr(path, '/');
    if (!slash || strcmp(slash + 1, component) != 0) return 0;
    *slash = '\0';
    return 1;
}

int main(int argc, char **argv) {
    (void)argv;
    if (argc != 1) return BOOT_ARGUMENTS;
    char actual[PATH_MAX], location[PATH_MAX], python_home[PATH_MAX], packages[PATH_MAX];
    uint32_t length = sizeof(actual);
    if (_NSGetExecutablePath(actual, &length) != 0 || !realpath(actual, location) ||
        !remove_tail(location, "AtlasReaderWorker") || !remove_tail(location, "Helpers")) return BOOT_BUNDLE;
    const char *end = strrchr(location, '/');
    if (!end || strcmp(end + 1, "Contents") != 0) return BOOT_BUNDLE;

    int home_len = snprintf(python_home, sizeof(python_home), "%s/Resources/python", location);
    int packages_len = snprintf(packages, sizeof(packages), "%s/lib/" PYTHON_DIR "/site-packages", python_home);
    if (home_len < 0 || (size_t)home_len >= sizeof(python_home) ||
        packages_len < 0 || (size_t)packages_len >= sizeof(packages)) return BOOT_BUNDLE;

    char worker_temp[PATH_MAX];
    size_t temp_len = confstr(_CS_DARWIN_USER_TEMP_DIR, worker_temp, sizeof(worker_temp));
    if (temp_len <= 1 || temp_len > sizeof(worker_temp) || setenv("TMPDIR", worker_temp, 1) != 0) return BOOT_TEMP;

    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.parse_argv = 0;
    config.site_import = 0;
    config.write_bytecode = 0;
    PyStatus status = PyConfig_SetBytesString(&config, &config.home, python_home);
    if (!PyStatus_Exception(status))
        status = PyConfig_SetString(&config, &config.run_module, L"atlas_core.document_service");
    if (!PyStatus_Exception(status))
        status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) return BOOT_PYTHON;

    PyObject *search = PySys_GetObject("path"); /* borrowed */
    PyObject *bundled = PyUnicode_DecodeFSDefault(packages);
    if (!search || !PyList_Check(search) || !bundled || PyList_Append(search, bundled) != 0) {
        Py_XDECREF(bundled);
        PyErr_Clear();
        Py_FinalizeEx();
        return BOOT_IMPORT_PATH;
    }
    Py_DECREF(bundled);
    return Py_RunMain();
}
