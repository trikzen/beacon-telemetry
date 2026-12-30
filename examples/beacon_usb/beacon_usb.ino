// Beacon over USB: no Wi-Fi and no sensor needed.
// Prints one JSON line every second. examples/usb_bridge.py reads the lines from the
// cable, adds the time, and sends them to Beacon.
// Needs the "esp32 by Espressif Systems" board package.

// The name you typed in Beacon's "+ Add" box. Capitals must match.
// The device key goes to usb_bridge.py, not here.
#define DEVICE_ID "esp32"

const unsigned long SEND_EVERY_MS = 1000;   // Beacon allows 300 readings a minute per key

unsigned long sequence = 0;   // counts readings since power-on
unsigned long lastSend = 0;

void setup() {
  Serial.begin(115200);
}

void loop() {
  if (millis() - lastSend < SEND_EVERY_MS) return;
  lastSend = millis();

  // To add a sensor, put its value in "data". Beacon draws a chart for each number.
  // chip_temp_c is the chip's own temperature, so it reads warmer than the room.
  Serial.printf("{\"device_id\":\"%s\",\"event_type\":\"status\",\"sequence\":%lu,"
                "\"data\":{\"chip_temp_c\":%.1f,\"uptime_s\":%lu}}\n",
                DEVICE_ID, ++sequence, temperatureRead(), millis() / 1000);
}
