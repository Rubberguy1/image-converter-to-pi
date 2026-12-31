// The library's Pi 5 driver, unchanged. It finds itself through a named section, which
// linkers throw out as unused unless it is also marked "retain".
#define used used, retain
#include "rp1/rp1_pio_support.c"
