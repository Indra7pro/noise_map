// Noise node: INMP441 -> SPL -> MQTT. Zero-config: finds Wi-Fi, finds the broker, names itself.
// Flash the SAME sketch on every node. Board: ESP32 Dev Module. Library: PubSubClient (Nick O'Leary).
//
// Wiring: INMP441 VDD->3V3, GND->GND, L/R->GND, SCK->GPIO32, WS->GPIO25, SD->GPIO33
#include <WiFi.h>
#include <WiFiMulti.h>
#include <WiFiUdp.h>
#include <PubSubClient.h>
#include <Preferences.h>
#include <driver/i2s.h>
#include <math.h>

// ---------------- USER CONFIG (only thing you may edit) ----------------
// Networks are tried in order of signal strength. First one matches `./run.sh --hotspot`.
static const char* NETWORKS[][2] = {
  {"NoiseMap",       "noisemap123"},
  {"YOUR_HOME_WIFI", "YOUR_PASSWORD"},   // optional, delete the line or leave as is
};
#define PROJECT_ID          "default"
#define SENSOR_ID_OVERRIDE  ""            // "" = auto name from MAC, e.g. S3A7F
// -----------------------------------------------------------------------

#define PIN_BCLK 32
#define PIN_WS   25
#define PIN_SD   33
#define I2S_PORT I2S_NUM_0
#define CHUNK 256

static const uint32_t SAMPLE_RATE = 16000;
static const uint32_t WINDOW_SAMPLES = SAMPLE_RATE;      // 1 s Leq window
static const float SPL_OFFSET = 120.0f;                  // -26 dBFS @ 94 dB SPL  =>  SPL = dBFS + 120
static const float FULL_SCALE = 8388608.0f;              // 2^23
static const float SPL_MAX = 120.0f;
static const uint16_t DISCOVERY_PORT = 4210;

struct Msg { float spl, dbfs, peak; };

WiFiMulti multi;
WiFiClient wifiClient;
PubSubClient mqtt(wifiClient);
Preferences prefs;
QueueHandle_t q;
char sensorId[24], topicSpl[96], topicStatus[96];
IPAddress brokerIP;
uint16_t brokerPort = 1883;
bool brokerKnown = false;

// ---------- broker discovery ----------
bool discoverBroker(IPAddress &ip, uint16_t &port) {
  WiFiUDP udp;
  if (!udp.begin(DISCOVERY_PORT + 1)) return false;
  for (int attempt = 0; attempt < 4; attempt++) {
    udp.beginPacket(IPAddress(255, 255, 255, 255), DISCOVERY_PORT);
    udp.print("NOISEMAP_DISCOVER");
    udp.endPacket();
    udp.beginPacket(WiFi.broadcastIP(), DISCOVERY_PORT);       // some APs drop 255.255.255.255
    udp.print("NOISEMAP_DISCOVER");
    udp.endPacket();
    uint32_t t0 = millis();
    while (millis() - t0 < 700) {
      if (udp.parsePacket() > 0) {
        char b[48];
        int n = udp.read(b, sizeof(b) - 1);
        b[n > 0 ? n : 0] = 0;
        if (strncmp(b, "NOISEMAP_BROKER ", 16) == 0) {
          port = atoi(b + 16);
          ip = udp.remoteIP();                                 // the laptop's own address
          udp.stop();
          return true;
        }
      }
      delay(10);
    }
  }
  udp.stop();
  return false;
}

void resolveBroker() {
  IPAddress ip; uint16_t port;
  if (discoverBroker(ip, port)) {
    brokerIP = ip; brokerPort = port;
    prefs.putUInt("bip", (uint32_t)ip); prefs.putUShort("bport", port);
    Serial.printf("Broker discovered: %s:%u\n", ip.toString().c_str(), port);
  } else if (prefs.getUInt("bip", 0)) {                        // last known good
    brokerIP = IPAddress(prefs.getUInt("bip")); brokerPort = prefs.getUShort("bport", 1883);
    Serial.println("Discovery failed, using last known broker");
  } else {                                                     // hotspot case: laptop is the gateway
    brokerIP = WiFi.gatewayIP(); brokerPort = 1883;
    Serial.println("Discovery failed, trying gateway");
  }
  mqtt.setServer(brokerIP, brokerPort);
  brokerKnown = true;
}

// ---------- network task (core 0): Wi-Fi, broker, publishing ----------
void netTask(void *) {
  int fails = 0;
  for (;;) {
    if (multi.run(10000) != WL_CONNECTED) { delay(300); brokerKnown = false; continue; }
    if (!brokerKnown) resolveBroker();
    if (!mqtt.connected()) {
      String cid = String("noisenode-") + sensorId;
      if (mqtt.connect(cid.c_str(), topicStatus, 1, true, "offline")) {
        mqtt.publish(topicStatus, "online", true);
        Serial.println("MQTT connected");
        fails = 0;
      } else {
        if (++fails >= 3) { brokerKnown = false; fails = 0; }  // maybe the laptop changed IP/port
        delay(1500);
        continue;
      }
    }
    Msg m, last; bool have = false;
    while (xQueueReceive(q, &m, 0) == pdTRUE) { last = m; have = true; }   // only newest matters
    if (have) {
      char p[128];
      snprintf(p, sizeof(p), "{\"sensor_id\":\"%s\",\"spl_db\":%.1f,\"dbfs\":%.1f,\"peak_db\":%.1f}",
               sensorId, last.spl, last.dbfs, last.peak);
      mqtt.publish(topicSpl, p);
      Serial.println(p);
    }
    mqtt.loop();
    delay(20);
  }
}

// ---------- audio ----------
float dcX1 = 0, dcY1 = 0;
inline float dcBlock(float x) { float y = x - dcX1 + 0.995f * dcY1; dcX1 = x; dcY1 = y; return y; }

void i2sInit() {
  i2s_config_t cfg = {};
  cfg.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX);
  cfg.sample_rate = SAMPLE_RATE;
  cfg.bits_per_sample = I2S_BITS_PER_SAMPLE_32BIT;
  cfg.channel_format = I2S_CHANNEL_FMT_ONLY_LEFT;
  cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
  cfg.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
  cfg.dma_buf_count = 8;
  cfg.dma_buf_len = CHUNK;
  i2s_pin_config_t pins = {};
  pins.mck_io_num = I2S_PIN_NO_CHANGE;
  pins.bck_io_num = PIN_BCLK;
  pins.ws_io_num = PIN_WS;
  pins.data_out_num = I2S_PIN_NO_CHANGE;
  pins.data_in_num = PIN_SD;
  i2s_driver_install(I2S_PORT, &cfg, 0, NULL);
  i2s_set_pin(I2S_PORT, &pins);
  i2s_zero_dma_buffer(I2S_PORT);
}

void setup() {
  Serial.begin(115200);
  if (strlen(SENSOR_ID_OVERRIDE)) strlcpy(sensorId, SENSOR_ID_OVERRIDE, sizeof(sensorId));
  else {
    uint64_t mac = ESP.getEfuseMac();
    snprintf(sensorId, sizeof(sensorId), "S%02X%02X", (uint8_t)(mac >> 32), (uint8_t)(mac >> 40));
  }
  snprintf(topicSpl, sizeof(topicSpl), "noisemap/%s/sensor/%s/spl", PROJECT_ID, sensorId);
  snprintf(topicStatus, sizeof(topicStatus), "noisemap/%s/sensor/%s/status", PROJECT_ID, sensorId);
  Serial.printf("Sensor id: %s\n", sensorId);

  prefs.begin("noisemap", false);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  for (auto &n : NETWORKS) if (strlen(n[0])) multi.addAP(n[0], n[1]);
  mqtt.setKeepAlive(15);
  mqtt.setSocketTimeout(3);

  q = xQueueCreate(4, sizeof(Msg));
  i2sInit();
  xTaskCreatePinnedToCore(netTask, "net", 8192, NULL, 1, NULL, 0);
}

void loop() {
  static int32_t buf[CHUNK];
  double sumSq = 0; float peak = 0; uint32_t n = 0;
  while (n < WINDOW_SAMPLES) {
    size_t bytes = 0;
    i2s_read(I2S_PORT, buf, sizeof(buf), &bytes, portMAX_DELAY);
    int got = bytes / sizeof(int32_t);
    for (int i = 0; i < got; i++) {
      float s = dcBlock((float)(buf[i] >> 8));
      sumSq += (double)s * s;
      float a = fabsf(s); if (a > peak) peak = a;
    }
    n += got;
  }
  float rms = sqrt(sumSq / n); if (rms < 1.0f) rms = 1.0f; if (peak < 1.0f) peak = 1.0f;
  Msg m;
  m.dbfs = 20.0f * log10f(rms * 1.41421356f / FULL_SCALE);
  m.spl  = fminf(m.dbfs + SPL_OFFSET, SPL_MAX);
  m.peak = fminf(20.0f * log10f(peak / FULL_SCALE) + SPL_OFFSET, SPL_MAX);
  xQueueSend(q, &m, 0);
}
