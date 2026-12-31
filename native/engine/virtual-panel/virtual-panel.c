// A pretend LED panel, to test the real matrix library on a computer without pins.
//
// Preloaded into a program (LD_PRELOAD), it hands the library a fake /dev/mem, notices
// every write to the GPIO registers, and follows along like the chips on a panel would:
// shift colors in on the clock, latch them on the strobe, light the addressed rows
// while output is enabled. After every full refresh it writes down how bright each LED
// was, in the library's own steps (0 to 2047).
//
//   VIRTUAL_PANEL=FILE       where to write it: u32 refreshes, u16 r, g, b per pixel
//   VIRTUAL_PANEL_SIZE=WxH   all panels of the one chain together (64x64)
//
// Only for x86-64 Linux, the "adafruit-hat" wiring and 11 PWM bits without dithering.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <fcntl.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <ucontext.h>
#include <unistd.h>

enum { PAGE = 4096, PLANES = 11, SET = 0x1C / 4, CLEAR = 0x28 / 4, TRAP_FLAG = 0x100, MAX_WIDTH = 1024 };
#define PIN(n) (1u << (n))
enum { OE = PIN(4), CLOCK = PIN(17), STROBE = PIN(21) };
static const uint32_t kAddress[5] = {PIN(22), PIN(26), PIN(27), PIN(20), PIN(24)};
static const uint32_t kColor[6] = {PIN(5), PIN(13), PIN(6), PIN(12), PIN(16), PIN(23)};

static int mem_fd = -1;
static volatile uint32_t *gpio;
static __thread uint32_t written;

static int width = 64, height = 64;
static uint32_t pins;
static uint8_t shift[MAX_WIDTH], latch[MAX_WIDTH];  // one bit per color pin
static unsigned shifted;
static int plane;
static uint16_t *levels;
static uint32_t *out;  // the file

static uint8_t colors(void) {
  uint8_t bits = 0;
  for (int i = 0; i < 6; ++i) bits |= (pins & kColor[i] ? 1 : 0) << i;
  return bits;
}

static void pins_changed(uint32_t now) {
  const uint32_t up = now & ~pins;
  pins = now;
  if (up & CLOCK) shift[shifted++ % width] = colors();
  if (up & STROBE) {
    // What went in last sits at the end; more than fits falls off the far side.
    for (int x = 0; x < width; ++x) latch[x] = shift[(shifted + x) % width];
    shifted = 0;
    memset(shift, 0, width);
  }
  if (!(up & OE)) return;
  // The light just went off. The library shows a row's planes from dim to bright.
  int row = 0;
  for (int i = 0; i < 5; ++i) row |= (pins & kAddress[i] ? 1 : 0) << i;
  row %= height / 2;
  for (int x = 0; x < width; ++x) {
    for (int i = 0; i < 6; ++i) {
      uint16_t *level = &levels[((row + (i / 3) * height / 2) * width + x) * 3 + i % 3];
      if (plane == 0) *level = 0;
      *level |= (latch[x] >> i & 1) << plane;
    }
  }
  plane = (plane + 1) % PLANES;
  if (plane == 0 && row == height / 2 - 1) {
    memcpy(out + 1, levels, width * height * 6);
    __atomic_fetch_add(out, 1, __ATOMIC_SEQ_CST);
  }
}

static void wrote(uint32_t reg, uint32_t value) {
  if (reg == SET) pins_changed(pins | value);
  if (reg == CLEAR) pins_changed(pins & ~value);
}

// What a plain "mov" is about to write. Returns its length, or 0 if it's another
// instruction.
static int decode(const greg_t *regs, uint32_t *value) {
  static const int kRegister[16] = {REG_RAX, REG_RCX, REG_RDX, REG_RBX, REG_RSP, REG_RBP, REG_RSI, REG_RDI,
                                    REG_R8,  REG_R9,  REG_R10, REG_R11, REG_R12, REG_R13, REG_R14, REG_R15};
  const uint8_t *const start = (const uint8_t *)regs[REG_RIP], *p = start;
  const int rex = (*p & 0xF0) == 0x40 ? *p++ : 0;
  const uint8_t op = *p++, modrm = *p++, mod = modrm >> 6, rm = modrm & 7;
  if ((op != 0x89 && op != 0xC7) || (rex & 8) || mod == 3) return 0;
  const uint8_t sib_base = rm == 4 ? *p++ & 7 : 0;
  if (mod == 1) p += 1;
  if (mod == 2 || (mod == 0 && (rm == 5 || (rm == 4 && sib_base == 5)))) p += 4;
  if (op == 0x89) {
    *value = regs[kRegister[(modrm >> 3 & 7) | (rex & 4 ? 8 : 0)]];
  } else {
    memcpy(value, p, 4);
    p += 4;
  }
  return p - start;
}

// A write to a register: do it ourselves, or let that one instruction through...
static void on_write(int sig, siginfo_t *info, void *context) {
  const uintptr_t at = (uintptr_t)info->si_addr;
  if (!gpio || at < (uintptr_t)gpio || at >= (uintptr_t)gpio + PAGE) {
    signal(sig, SIG_DFL);  // a real crash
    return;
  }
  written = (at - (uintptr_t)gpio) / 4;
  uint32_t value;
  greg_t *const regs = ((ucontext_t *)context)->uc_mcontext.gregs;
  const int length = decode(regs, &value);
  if (length) {
    regs[REG_RIP] += length;
    wrote(written, value);
    return;
  }
  mprotect((void *)gpio, PAGE, PROT_READ | PROT_WRITE);
  ((ucontext_t *)context)->uc_mcontext.gregs[REG_EFL] |= TRAP_FLAG;
}

// ...and see what it wrote.
static void after_write(int sig, siginfo_t *info, void *context) {
  (void)sig, (void)info;
  ((ucontext_t *)context)->uc_mcontext.gregs[REG_EFL] &= ~TRAP_FLAG;
  wrote(written, gpio[written]);
  mprotect((void *)gpio, PAGE, PROT_READ);
}

// The Pi's microsecond counter.
static void *tick(void *counter) {
  for (;;) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    *(volatile uint32_t *)counter = now.tv_sec * 1000000u + now.tv_nsec / 1000;
    usleep(20);
  }
  return NULL;
}

static int plug_in(void) {
  const char *path = getenv("VIRTUAL_PANEL"), *size = getenv("VIRTUAL_PANEL_SIZE");
  if (size) sscanf(size, "%dx%d", &width, &height);
  if (!path || width < 1 || width > MAX_WIDTH || height < 2) return -1;
  int (*real_open)(const char *, int, ...) = dlsym(RTLD_NEXT, "open");
  const size_t bytes = 4 + width * height * 6;
  const int file = real_open(path, O_RDWR | O_CREAT | O_TRUNC, 0666);
  if (file < 0 || ftruncate(file, bytes) != 0) return -1;
  out = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, file, 0);
  close(file);
  levels = calloc(width * height * 3, 2);
  mem_fd = memfd_create("mem", 0);
  if (ftruncate(mem_fd, 0x40000000L) != 0) return -1;

  struct sigaction action = {.sa_flags = SA_SIGINFO | SA_NODEFER};
  action.sa_sigaction = on_write;
  sigaction(SIGSEGV, &action, NULL);
  action.sa_sigaction = after_write;
  sigaction(SIGTRAP, &action, NULL);
  return 0;
}

int open(const char *path, int flags, ...) {
  va_list args;
  va_start(args, flags);
  const int mode = va_arg(args, int);
  va_end(args);
  if (strcmp(path, "/dev/mem") == 0) {
    if (mem_fd < 0 && plug_in() != 0) return -1;
    return dup(mem_fd);
  }
  // The library also tunes the kernel; not on this computer.
  if ((strncmp(path, "/proc/sys/", 10) == 0 || strncmp(path, "/sys/", 5) == 0) && (flags & O_ACCMODE) != O_RDONLY) return -1;
  int (*real_open)(const char *, int, ...) = dlsym(RTLD_NEXT, "open");
  return real_open(path, flags, mode);
}

void *mmap(void *addr, size_t length, int prot, int flags, int fd, off_t offset) {
  static void *(*real_mmap)(void *, size_t, int, int, int, off_t);
  if (!real_mmap) real_mmap = dlsym(RTLD_NEXT, "mmap");
  void *at = real_mmap(addr, length, prot, flags, fd, offset);
  if (mem_fd < 0 || at == MAP_FAILED || !(offset >> 24)) return at;
  if ((offset & 0xffffff) == 0x200000) {
    gpio = at;
    mprotect(at, PAGE, PROT_READ);
  } else if ((offset & 0xffffff) == 0x3000) {
    pthread_t thread;
    pthread_create(&thread, NULL, tick, (uint32_t *)at + 1);
  }
  return at;
}
