#include <Wire.h>
#include <Adafruit_ADS1X15.h>
#include "BluetoothSerial.h"

BluetoothSerial SerialBT;
Adafruit_ADS1115 ads;

// --- I2C & ADS1115 Configuration ---
const int I2C_SDA_PIN = 21;
const int I2C_SCL_PIN = 22;
const uint8_t ADS1115_I2C_ADDR = 0x48;

// --- Sensor Channel Configuration ---
// Temporary 3-sensor setup on ADS1115:
//   Index 0 -> A0 (Thumb)
//   Index 1 -> A1 (Index)
//   Index 2 -> A2 (Middle)
// To expand to 5 sensors later, update NUM_SENSORS / channel mappings to
// include Ring and Pinky (e.g., ADS1115 A3 plus a second ADS1115 or ADC channel).
const uint8_t ADS_CHANNELS[] = {0, 1, 2};
const int NUM_SENSORS = sizeof(ADS_CHANNELS) / sizeof(ADS_CHANNELS[0]);

// --- Sampling & Averaging Configuration ---
// Target scan interval: 20 ms (~50 complete 3-sensor scans per second)
const unsigned long SAMPLE_INTERVAL_MS = 20;

// Accumulate 5 complete scans before computing per-sensor arithmetic mean
// 5 scans * 20 ms = ~100 ms per transmitted packet (~10 packets per second)
const int SAMPLES_PER_AVERAGE = 5;

// --- Timing & Accumulator State ---
unsigned long lastSampleTime = 0;
long sensorAccumulators[NUM_SENSORS] = {0};
int sampleCount = 0;
bool adsInitialized = false;

bool initADS1115() {
  if (!ads.begin(ADS1115_I2C_ADDR, &Wire)) {
    return false;
  }
  ads.setGain(GAIN_ONE);                 // +/- 4.096V range (initial setting for 3.3V sensors)
  ads.setDataRate(RATE_ADS1115_860SPS);  // 860 SPS (~1.16 ms/conversion) to fit 3-channel scan within 20 ms
  return true;
}

void setup() {
  Serial.begin(115200);

  // Initialize I2C on ESP32 GPIO21 (SDA) and GPIO22 (SCL)
  Wire.begin(I2C_SDA_PIN, I2C_SCL_PIN);
  Wire.setClock(100000);

  adsInitialized = initADS1115();
  if (adsInitialized) {
    Serial.println("ADS1115 initialized at 0x48 (GAIN_ONE, 860 SPS).");
  } else {
    Serial.println("ERROR: Failed to initialize ADS1115 at 0x48!");
  }

  SerialBT.begin("SignSpeak-Glove");
  Serial.println("SignSpeak-Glove Bluetooth stream initialized.");

  lastSampleTime = millis();
}

void loop() {
  unsigned long currentMillis = millis();

  if (!adsInitialized) {
    if (currentMillis - lastSampleTime >= 1000) {
      lastSampleTime = currentMillis;
      adsInitialized = initADS1115();
      if (adsInitialized) {
        Serial.println("ADS1115 initialized at 0x48 (GAIN_ONE, 860 SPS).");
      } else {
        Serial.println("ERROR: ADS1115 not detected at 0x48. Retrying...");
      }
    }
    return;
  }

  // Non-blocking scan interval check (~20 ms target per complete 3-sensor scan)
  if (currentMillis - lastSampleTime < SAMPLE_INTERVAL_MS) {
    return;
  }

  // Advance target tick before performing I2C reads so ADS1115 conversion time
  // (~3.5 ms total at 860 SPS) and I2C overhead do not add cumulative period drift.
  if (currentMillis - lastSampleTime >= 2 * SAMPLE_INTERVAL_MS) {
    lastSampleTime = currentMillis;
  } else {
    lastSampleTime += SAMPLE_INTERVAL_MS;
  }

  // 1. Perform one complete sequential scan across A0 (thumb), A1 (index), A2 (middle)
  for (int i = 0; i < NUM_SENSORS; i++) {
    int16_t reading = ads.readADC_SingleEnded(ADS_CHANNELS[i]);
    sensorAccumulators[i] += reading;
  }
  sampleCount++;

  // 2. When 5 complete scans have been accumulated (~100 ms):
  if (sampleCount >= SAMPLES_PER_AVERAGE) {
    String line = "";
    line.reserve(32);

    for (int i = 0; i < NUM_SENSORS; i++) {
      long avgVal = sensorAccumulators[i] / SAMPLES_PER_AVERAGE;
      line += avgVal;
      if (i < NUM_SENSORS - 1) {
        line += ',';
      }
      sensorAccumulators[i] = 0;  // Reset accumulator for next averaging window
    }
    sampleCount = 0;

    // 3. Send one packet per line: thumb,index,middle
    SerialBT.println(line);

    // Keep USB Serial debugging output identical
    Serial.println(line);
  }
}
