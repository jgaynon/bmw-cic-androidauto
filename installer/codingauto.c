/* USB installer helper: enable a disabled REMOTE_HMI so HmiMain will load non-PIM
 * plugins (AAPlugin included). Without this, CIC builds with REMOTE_HMI = nicht_aktiv
 * refuse every plugin except "PIM" before the plugin code ever runs (issue #43).
 *
 * Exit codes: 0 unchanged, 10 changed (installer reboots), 20 error.
 *
 * The change is applied with `codingtool set gHMI fREMOTE_HMI vAKTIV` (the CIC's own
 * coding writer, which keeps the block's signature/checksum valid so the change survives
 * a reboot), after backing up the raw HMI coding block to AADUMP/HMI-<crc>.bin on the
 * stick. Only a confirmed disabled (nicht_aktiv) state is touched; restricted and unknown
 * states are left alone. A failed/incorrect write is rolled back to nicht_aktiv. */
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>
#include <errno.h>

#ifndef TEST_CODING
#define HMI "/dev/eeprom/Coding/Cod_Master/HMI"
#define TOOL "/opt/bin/codingtool"
#else
#define HMI "HMI"
#define TOOL "./codingtool"
#endif
#define BACKUP "AADUMP" /* the installer runs this helper from the USB stick root */

enum { SIZE = 120, BYTE = 0x13, MASK = 0x38, ACTIVE = 0x08 };

static uint32_t crc32(uint32_t crc, const unsigned char *p, size_t n)
{
    while (n--) {
        int i;
        crc ^= *p++;
        for (i = 0; i < 8; ++i)
            crc = (crc >> 1) ^ ((crc & 1) ? 0xedb88320u : 0);
    }
    return crc;
}

/* Fingerprint the coding table provider. Unrelated to the CIC coding CRC. */
static int known_tool(void)
{
    unsigned char buf[4096];
    uint32_t crc = 0xffffffffu;
    size_t n, total = 0;
    FILE *f = fopen(TOOL, "rb");
    if (!f) return 0;
    while ((n = fread(buf, 1, sizeof buf, f)) != 0) {
        total += n;
        crc = crc32(crc, buf, n);
    }
    if (ferror(f)) total = 0;
    fclose(f);
    crc ^= 0xffffffffu;
    printf("REMOTE_HMI TOOL size=%lu crc=%08lx\n", (unsigned long)total, (unsigned long)crc);
    return (total == 163692 && crc == 0xa7cbd3b7u) ||
           (total == 155896 && crc == 0xc69caf2au);   /* the two known codingtool builds */
}

/* codingtool get gHMI fREMOTE_HMI prints e.g.
 *   "codingtool set  gHMI fREMOTE_HMI vNICHT_AKTIV # 0x0 "
 * Parse the value token and the " # 0xN" code (the spacing varies by build). */
static int state(void)
{
    char line[256], code[20] = "";
    FILE *f = popen(TOOL " get gHMI fREMOTE_HMI", "r");
    int result = -1;
    if (!f) return -1;
    if (fgets(line, sizeof line, f)) {
        char *hash = strstr(line, "# ");
        if (hash) sscanf(hash + 2, "%19s", code);
        if (strstr(line, "vNICHT_AKTIV") && strstr(code, "0x0")) result = 0;
        else if (strstr(line, "vAKTIV") && strstr(code, "0x1")) result = 0x08;
        else if (strstr(line, "vRESTRICTED") && strstr(code, "0x2")) result = 0x10;
    }
    if (fgetc(f) != EOF || ferror(f)) result = -1;
    if (pclose(f) != 0) result = -1;
    return result;
}

static int load(const char *path, unsigned char *data)
{
    FILE *f = fopen(path, "rb");
    int ok;
    if (!f) return 0;
    ok = fread(data, 1, SIZE, f) == SIZE && fgetc(f) == EOF && !ferror(f);
    return fclose(f) == 0 && ok;
}

static int matches(const char *path, const unsigned char *expected)
{
    unsigned char data[SIZE];
    return load(path, data) && !memcmp(data, expected, SIZE);
}

static int backup(const unsigned char *data)
{
    char path[96];
    int fd, ok;
    uint32_t id = crc32(0xffffffffu, data, SIZE) ^ 0xffffffffu;
    snprintf(path, sizeof path, BACKUP "/HMI-%08lx.bin", (unsigned long)id);
    printf("REMOTE_HMI BACKUP %s\n", path);
    fd = open(path, O_WRONLY | O_CREAT | O_EXCL, 0600);
    if (fd < 0) return errno == EEXIST && matches(path, data);
    ok = write(fd, data, SIZE) == SIZE && fsync(fd) == 0;
    if (close(fd) || !ok || !matches(path, data)) {
        unlink(path);
        return 0;
    }
    return 1;
}

static int set_value(const char *value)
{
    char cmd[96];
    int rc;
    snprintf(cmd, sizeof cmd, "%s set gHMI fREMOTE_HMI %s", TOOL, value);
    printf("REMOTE_HMI RUN: %s\n", cmd);
    rc = system(cmd);
    printf("REMOTE_HMI RUN rc=%d\n", rc);
    return rc == 0;
}

static int store_block(const unsigned char *data)
{
    int fd = open(HMI, O_WRONLY);
    int ok;
    if (fd < 0) return 0;
    ok = write(fd, data, SIZE) == SIZE;
    return close(fd) == 0 && ok;
}

/* Fallback for CIC builds whose codingtool refuses 'set' ("Writing of Coding Values
 * not allowed"): flip the verified-zero field bit in the HMI coding block directly, as
 * upstream feat/codingauto did. codingtool get then reports vAKTIV and HmiMain loads
 * the plugin. The block's signature is not updated; a coding restore may revert it. */
static int raw_activate(const unsigned char *before)
{
    unsigned char after[SIZE];
    if (before[BYTE] & MASK) return 0;
    memcpy(after, before, SIZE);
    after[BYTE] |= ACTIVE;
    if (!matches(HMI, before)) return 0;
    if (!store_block(after)) return 0;
    return matches(HMI, after) && state() == 0x08;
}

static int activate(void)
{
    unsigned char before[SIZE];
    int current = state();
    if (current == 0x10) { puts("REMOTE_HMI SKIP_RESTRICTED"); return 0; }
    if (current < 0) { puts("REMOTE_HMI SKIP_UNKNOWN_STATE"); return 0; }
    if (current == 0x08) {
        puts("REMOTE_HMI ALREADY_ACTIVE: re-asserting via codingtool");
        if (set_value("vAKTIV") && state() == 0x08) puts("REMOTE_HMI ACTIVE_PERSISTED");
        else puts("REMOTE_HMI ALREADY_ACTIVE (codingtool set refused; leaving as is)");
        return 0;
    }
    if (current != 0) { puts("REMOTE_HMI SKIP_UNKNOWN_STATE"); return 0; }
    if (!load(HMI, before)) { puts("REMOTE_HMI SKIP_NO_BLOCK_READ"); return 0; }
    if (before[BYTE] & MASK) { puts("REMOTE_HMI SKIP_UNKNOWN_STATE"); return 0; }
    if (!backup(before)) { puts("REMOTE_HMI BACKUP_FAILED"); return 20; }
    if (set_value("vAKTIV") && state() == 0x08) {
        puts("REMOTE_HMI ACTIVATED_VERIFIED");
        return 10;
    }
    if (state() != 0) { puts("REMOTE_HMI UNEXPECTED_STATE_AFTER_SET"); return 20; }
    puts("REMOTE_HMI codingtool set refused/failed: trying raw block write");
    if (raw_activate(before)) {
        puts("REMOTE_HMI ACTIVATED_VERIFIED_RAW (codingtool refused set; not signature-updated)");
        return 10;
    }
    puts("REMOTE_HMI SET_FAILED: restoring original block");
    if (!matches(HMI, before)) store_block(before);
    return 20;
}

int main(void)
{
    if (!known_tool()) { puts("REMOTE_HMI SKIP_UNKNOWN_TOOL"); return 0; }
    return activate();
}
