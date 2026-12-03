#include "BluetoothSerial.h"
#include <Wire.h>

BluetoothSerial SerialBT;

// --- Pin & Sensor Configuration ---
// 5 flex sensors on ESP32 ADC1 pins: {Thumb, Index, Middle, Ring, Pinky}
const int PINS[] = {34, 32, 33, 35, 36};
const int N = sizeof(PINS) / sizeof(PINS[0]);

// --- MPU6050 I2C Configuration ---
const int MPU_ADDR = 0x68;
const int MPU_SDA = 21;
const int MPU_SCL = 22;
const int MPU_AXES = 6; // ax, ay, az, gx, gy, gz
bool mpuAvailable = false;

// --- Sampling & Averaging Configuration ---
// Target sampling rate: 50 Hz (one sample taken approximately every 20 ms)
const unsigned long SAMPLE_INTERVAL_MS = 20;

// Accumulate 5 consecutive samples before computing arithmetic mean and transmitting
// 5 samples * 20 ms = ~100 ms per transmitted packet (target output rate: 10 Hz)
const int SAMPLES_PER_AVERAGE = 5;

// --- Timing & Accumulator State ---
unsigned long lastSampleTime = 0;
long pinAccumulators[N] = {0};
long mpuAccumulators[MPU_AXES] = {0};
int sampleCount = 0;

bool initMPU6050() {
  Wire.begin(MPU_SDA, MPU_SCL);
  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x6B); // PWR_MGMT_1 register
  Wire.write(0);    // Wake up MPU6050
  return (Wire.endTransmission(true) == 0);
}

void readMPU6050(int16_t* axes) {
  for (int i = 0; i < MPU_AXES; i++) {
    axes[i] = 0;
  }
  if (!mpuAvailable) {
    return;
  }

  Wire.beginTransmission(MPU_ADDR);
  Wire.write(0x3B); // Starting with ACCEL_XOUT_H
  if (Wire.endTransmission(false) != 0) {
    return;
  }

  if (Wire.requestFrom(MPU_ADDR, 14, true) != 14) {
    return;
  }

  axes[0] = (Wire.read() << 8) | Wire.read(); // ax
  axes[1] = (Wire.read() << 8) | Wire.read(); // ay
  axes[2] = (Wire.read() << 8) | Wire.read(); // az
  Wire.read(); Wire.read();                   // skip temperature
  axes[3] = (Wire.read() << 8) | Wire.read(); // gx
  axes[4] = (Wire.read() << 8) | Wire.read(); // gy
  axes[5] = (Wire.read() << 8) | Wire.read(); // gz
}

void setup() {
  Serial.begin(115200);
  analogReadResolution(12);
  for (int i = 0; i < N; i++) {
    analogSetPinAttenuation(PINS[i], ADC_11db);
  }

  mpuAvailable = initMPU6050();
  SerialBT.begin("SignSpeak-Glove");
  Serial.println("SignSpeak-Glove Bluetooth stream initialized.");
  if (mpuAvailable) {
    Serial.println("MPU6050 detected.");
  } else {
    Serial.println("MPU6050 not detected; streaming 0s for MPU axes.");
  }
}

void loop() {
  unsigned long currentMillis = millis();

  // Non-blocking sampling interval check (~20 ms / 50 Hz)
  if (currentMillis - lastSampleTime < SAMPLE_INTERVAL_MS) {
    return;
  }

  // Prevent drift while handling any large hiccups gracefully
  if (currentMillis - lastSampleTime >= 2 * SAMPLE_INTERVAL_MS) {
    lastSampleTime = currentMillis;
  } else {
    lastSampleTime += SAMPLE_INTERVAL_MS;
  }

  // 1. Read each configured flex sensor pin and MPU6050, then accumulate
  for (int i = 0; i < N; i++) {
    pinAccumulators[i] += analogRead(PINS[i]);
  }
  int16_t mpuAxes[MPU_AXES];
  readMPU6050(mpuAxes);
  for (int i = 0; i < MPU_AXES; i++) {
    mpuAccumulators[i] += mpuAxes[i];
  }
  sampleCount++;

  // 2. When 5 consecutive samples have been accumulated (~100 ms):
  if (sampleCount >= SAMPLES_PER_AVERAGE) {
    String line = "";
    for (int i = 0; i < N; i++) {
      long avgVal = pinAccumulators[i] / SAMPLES_PER_AVERAGE;
      line += avgVal;
      line += ',';
      pinAccumulators[i] = 0; // Reset accumulator for next averaging window
    }
    for (int i = 0; i < MPU_AXES; i++) {
      long avgMpu = mpuAccumulators[i] / SAMPLES_PER_AVERAGE;
      line += avgMpu;
      if (i < MPU_AXES - 1) {
        line += ',';
      }
      mpuAccumulators[i] = 0; // Reset accumulator for next averaging window
    }
    sampleCount = 0; // Reset sample counter

    // 3. Send 5 flex + 6 MPU6050 comma-separated integers per Bluetooth line
    SerialBT.println(line);

    // Keep USB Serial debugging output active and identical without blocking
    Serial.println(line);
  }
}
