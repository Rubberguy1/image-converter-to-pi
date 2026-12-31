// The few things the engine needs from the matrix library.
//
// Not through the library's own C interface: that one reads 0 as "not set", so a GPIO
// slowdown of 0 would quietly become 1.
#include <new>

#include "graphics.h"
#include "led-matrix.h"

using rgb_matrix::FrameCanvas;
using rgb_matrix::RGBMatrix;

extern "C" {

// Same order as MatrixOptions in hardware.rs.
struct MatrixOptions {
  const char *hardware_mapping;
  const char *panel_type;
  int rows, cols, chain, parallel;
  int brightness;
  int pwm_bits, pwm_lsb_nanoseconds, pwm_dither_bits;
  int limit_refresh_rate_hz;
  int gpio_slowdown, slowdown_data, slowdown_clock;
  int multiplexing, row_address_type;
  int show_refresh;
};

struct Matrix {
  RGBMatrix *matrix;
  FrameCanvas *next;
};

// NULL if the library refuses the options or can't reach the pins; it says why on
// stderr. Gives up root once it has the pins.
Matrix *matrix_open(const MatrixOptions *o) {
  RGBMatrix::Options options;
  options.hardware_mapping = o->hardware_mapping;
  options.panel_type = o->panel_type;
  options.rows = o->rows;
  options.cols = o->cols;
  options.chain_length = o->chain;
  options.parallel = o->parallel;
  options.brightness = o->brightness;
  options.pwm_bits = o->pwm_bits;
  options.pwm_lsb_nanoseconds = o->pwm_lsb_nanoseconds;
  options.pwm_dither_bits = o->pwm_dither_bits;
  options.limit_refresh_rate_hz = o->limit_refresh_rate_hz;
  options.multiplexing = o->multiplexing;
  options.row_address_type = o->row_address_type;
  options.show_refresh_rate = o->show_refresh != 0;
  rgb_matrix::RuntimeOptions runtime;
  runtime.gpio_slowdown = o->gpio_slowdown;
  runtime.slowdown_data = o->slowdown_data;
  runtime.slowdown_clock = o->slowdown_clock;
  runtime.drop_privileges = 1;

  RGBMatrix *matrix = RGBMatrix::CreateFromOptions(options, runtime);
  if (matrix == NULL) return NULL;
  return new Matrix{matrix, matrix->CreateFrameCanvas()};
}

int matrix_width(const Matrix *m) { return m->matrix->width(); }
int matrix_height(const Matrix *m) { return m->matrix->height(); }

// Shows a picture of exactly the matrix's size. Waits for the running refresh to end.
void matrix_show(Matrix *m, const uint8_t *rgb, size_t bytes) {
  rgb_matrix::SetImage(m->next, 0, 0, rgb, bytes, m->matrix->width(), m->matrix->height(), false);
  m->next = m->matrix->SwapOnVSync(m->next);
}

// Waits for the running refresh to end.
void matrix_wait(Matrix *m) { m->matrix->SwapOnVSync(NULL); }

// For pictures shown from now on.
void matrix_set_brightness(Matrix *m, uint8_t percent) { m->matrix->SetBrightness(percent); }

// Switches the panel off.
void matrix_close(Matrix *m) {
  delete m->matrix;
  delete m;
}

}  // extern "C"
