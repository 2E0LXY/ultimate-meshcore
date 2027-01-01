#include "MQTTUplink.h"
#include "NetPacket.h"
#include "ControlCmd.h"
#include "JoinCode.h"
#include "Enrol.h"
#include <helpers/umc/UmcBootId.h>
#include <helpers/umc/UmcHealth.h>

#ifndef UMCNET_ENROL_USER
#define UMCNET_ENROL_USER "enrol"                      // the public account a repeater knocks with; it can only send and receive enrolment messages
#endif
#ifndef UMCNET_ENROL_PASSWORD
#define UMCNET_ENROL_PASSWORD "enrol-open-door-v1"     // deliberately public: it opens nothing but the doorbell
#endif

#ifndef UMCNET_DEFAULT_HOST
#define UMCNET_DEFAULT_HOST "net.2e0lxy.uk"      // the broker a join code points at unless it names another
#endif
#include "MQTTCaCerts.h"

#ifdef WITH_MQTT_UPLINK

#if defined(ESP_PLATFORM)

#include <helpers/ESP32Board.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <esp_idf_version.h>
#include <esp_heap_caps.h>
#include <esp_system.h>
#if defined(CONFIG_MBEDTLS_CERTIFICATE_BUNDLE)
#include <esp_err.h>
extern "C" esp_err_t esp_crt_bundle_attach(void* conf);
#define MQTT_USE_CRT_BUNDLE 1
#define MQTT_CRT_BUNDLE_ATTACH esp_crt_bundle_attach
#endif
#include <helpers/TxtDataHelpers.h>
#include <ctype.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <time.h>

#ifndef FIRMWARE_VERSION
  #define FIRMWARE_VERSION "v1.14.1"
#endif

#ifndef FIRMWARE_BUILD_DATE
  #define FIRMWARE_BUILD_DATE "20 Mar 2026"
#endif

#ifndef CLIENT_VERSION
  #define CLIENT_VERSION "eastmesh-observer"
#endif

#ifndef CLIENT_ENV
  #define CLIENT_ENV "unknown"
#endif

#ifndef MQTT_DEBUG
  #define MQTT_DEBUG 0
#endif

#if MQTT_DEBUG
  #define LOG_CAT(tag, fmt, ...) Serial.printf("[" tag "] " fmt "\n", ##__VA_ARGS__)
  #define MQTT_LOG(fmt, ...) LOG_CAT("MQTT", fmt, ##__VA_ARGS__)
#else
  #define LOG_CAT(...) do { } while (0)
  #define MQTT_LOG(...) do { } while (0)
#endif

namespace {
constexpr unsigned long kBrokerRetryBaseMillis = 10000;
constexpr unsigned long kBrokerRetryMaxMillis = 300000;
constexpr unsigned long kHeapHeadroomRetryMillis = 30000;
constexpr unsigned long kWsPreflightTimeoutMillis = 5000;
constexpr unsigned long kTokenRefreshEventWindowMs = 2UL * 60UL * 1000UL;
constexpr size_t kBrokerTokenSize = 640;
constexpr size_t kWsTransportBufferSize = 1024;
constexpr size_t kWsPreflightResponseSize = kWsTransportBufferSize;
constexpr size_t kDualBrokerMinFreeHeap = 80U * 1024U;
constexpr size_t kDualBrokerMinLargestHeap = 32U * 1024U;
constexpr time_t kTokenLifetimeSecs = 6UL * 60UL * 60UL;
constexpr time_t kTokenRefreshSlackSecs = 300;
constexpr time_t kMinSaneEpoch = 1735689600;  // 2025-01-01T00:00:00Z

unsigned long getBrokerRetryDelayMillis(uint8_t failures) {
  unsigned long delay_ms = kBrokerRetryBaseMillis;
  if (failures > 0) {
    uint8_t shifts = min<uint8_t>(failures - 1, 5);
    delay_ms <<= shifts;
  }
  if (delay_ms > kBrokerRetryMaxMillis) {
    delay_ms = kBrokerRetryMaxMillis;
  }
  return delay_ms;
}

char* allocScratchBuffer(size_t size) {
  void* ptr = heap_caps_malloc(size, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (ptr == nullptr) {
    ptr = heap_caps_malloc(size, MALLOC_CAP_8BIT);
  }
  return static_cast<char*>(ptr);
}

void freeScratchBuffer(void* ptr) {
  if (ptr != nullptr) {
    heap_caps_free(ptr);
  }
}

bool containsIgnoreCase(const char* haystack, const char* needle) {
  if (haystack == nullptr || needle == nullptr || needle[0] == 0) {
    return false;
  }
  const size_t needle_len = strlen(needle);
  for (const char* scan = haystack; *scan != 0; ++scan) {
    if (strncasecmp(scan, needle, needle_len) == 0) {
      return true;
    }
  }
  return false;
}

#if MQTT_DEBUG
void logMqttMemorySnapshot(const char* phase, const char* broker_label = nullptr) {
  MQTT_LOG("mem phase=%s broker=%s uptime_ms=%lu heap_free=%u heap_min=%u heap_max=%u psram_free=%u psram_min=%u "
           "psram_max=%u",
           phase != nullptr ? phase : "-",
           broker_label != nullptr ? broker_label : "-",
           millis(),
           ESP.getFreeHeap(),
           ESP.getMinFreeHeap(),
           ESP.getMaxAllocHeap(),
           ESP.getFreePsram(),
           ESP.getMinFreePsram(),
           ESP.getMaxAllocPsram());
}
#else
void logMqttMemorySnapshot(const char*, const char* = nullptr) {
}
#endif

}

const MQTTUplink::BrokerSpec MQTTUplink::kBrokerSpecs[kBrokerCount] = {
    {"eastmesh-au", "eastmesh-au", "mqtt2.eastmesh.au", "wss://mqtt2.eastmesh.au:443/mqtt", kEastmeshBit, false, 0},
    {"meshmapper", "meshmapper", "mqtt.meshmapper.net", "wss://mqtt.meshmapper.net:443/mqtt", kMeshmapperBit, false, 0},
    // waev enforces a shorter max token lifetime than the curated default; match its documented config.
    {"waev", "waev", "mqtt.waev.app", "wss://mqtt.waev.app:443/mqtt", kWaevBit, false, 3600},
    // LetsMesh Packet Analyzer endpoints (EU and US), using MeshCore identity JWT authentication.
    {"letsmesh-eu", "letsmesh-eu", "mqtt-eu-v1.letsmesh.net", "wss://mqtt-eu-v1.letsmesh.net:443/mqtt",
     kLetsmeshEuBit, false, 0},
    {"letsmesh-us", "letsmesh-us", "mqtt-us-v1.letsmesh.net", "wss://mqtt-us-v1.letsmesh.net:443/mqtt",
     kLetsmeshUsBit, false, 0},
    {"custom", "custom", nullptr, nullptr, kCustomBit, true, 0},
};

MQTTUplink* MQTTUplink::_self = nullptr;

MQTTUplink::MQTTUplink(mesh::RTCClock& rtc, mesh::LocalIdentity& identity)
    : _fs(nullptr), _rtc(&rtc), _identity(&identity), _running(false), _last_status_publish(0),
      _token_refresh_count(0), _abandoned_client_count(0), _token_refresh_active_until_ms(0), _last_status{}, _node_name(nullptr), _network(nullptr)
       {
  _self = this;
  memset(_device_id, 0, sizeof(_device_id));
  MQTTPrefsStore::setDefaults(_prefs);
  for (size_t i = 0; i < kBrokerCount; ++i) {
    memset(&_brokers[i], 0, sizeof(_brokers[i]));
    _brokers[i].spec = &kBrokerSpecs[i];
  }
  MQTT_LOG("uplink init");
}

const char* MQTTUplink::getClientVersion() const {
  return CLIENT_VERSION;
}

const char* MQTTUplink::getClientEnv() const {
  return CLIENT_ENV;
}

bool MQTTUplink::savePrefs() {
  return MQTTPrefsStore::save(_fs, _prefs);
}

bool MQTTUplink::isTokenRefreshInProgress() const {
  return _token_refresh_active_until_ms != 0 &&
         static_cast<long>(millis() - _token_refresh_active_until_ms) < 0;
}

bool MQTTUplink::hasEnabledBroker() const {
  return (_prefs.enabled_mask & kBrokerMask) != 0;
}

uint8_t MQTTUplink::countEnabledBrokers() const {
  uint8_t count = 0;
  for (const BrokerState& broker : _brokers) {
    if (broker.spec != nullptr && (_prefs.enabled_mask & broker.spec->bit) != 0) {
      ++count;
    }
  }
  return count;
}

uint8_t MQTTUplink::countConnectedBrokers() const {
  uint8_t count = 0;
  for (const BrokerState& broker : _brokers) {
    if (broker.spec != nullptr && broker.connected) {
      ++count;
    }
  }
  return count;
}

bool MQTTUplink::isUnsetIataValue(const char* iata) {
  return iata == nullptr || iata[0] == 0 || strcmp(iata, MQTT_UNSET_IATA) == 0;
}

const char* MQTTUplink::brokerCaCert(const BrokerSpec& spec) {
  // Note: ESP32 targets with the certificate bundle attach it instead of these PEMs;
  // this fallback only applies on builds without CONFIG_MBEDTLS_CERTIFICATE_BUNDLE.
  if (spec.bit == kEastmeshBit || spec.bit == kMeshmapperBit) {
    // eastmesh.au switched from Let's Encrypt to a Google Trust Services WE1
    // wildcard cert (July 2026); trust both so a switch back doesn't brick uplinks.
    return mqtt_ca_certs::kCombinedPem;  // ISRG Root X1 + GTS WE1
  }
  // waev (mqtt.waev.app) presents a Google Trust Services WE1 chain, same issuer as LetsMesh.
  return mqtt_ca_certs::kLetsmeshWe1Pem;  // Google Trust Services WE1
}

const char* MQTTUplink::brokerHost(const BrokerState& broker) const {
  if (broker.spec == nullptr) {
    return "";
  }
  return broker.spec->custom ? _prefs.custom_host : broker.spec->host;
}

uint16_t MQTTUplink::brokerPort(const BrokerState& broker) const {
  if (broker.spec != nullptr && broker.spec->custom) {
    return _prefs.custom_port != 0 ? _prefs.custom_port : 1883;
  }
  return 443;
}

bool MQTTUplink::brokerUsesWss(const BrokerState& broker) const {
  if (broker.spec == nullptr) {
    return false;
  }
  return !broker.spec->custom || _prefs.custom_transport == 1;
}

const char* MQTTUplink::brokerUri(BrokerState& broker) const {
  if (broker.spec == nullptr) {
    return "";
  }
  if (broker.spec->uri != nullptr) {
    return broker.spec->uri;
  }
  if (brokerUsesWss(broker)) {
    snprintf(broker.uri, sizeof(broker.uri), "wss://%s:%u/mqtt", brokerHost(broker),
             static_cast<unsigned>(brokerPort(broker)));
  } else {
    snprintf(broker.uri, sizeof(broker.uri), "mqtt://%s:%u", brokerHost(broker),
             static_cast<unsigned>(brokerPort(broker)));
  }
  return broker.uri;
}

bool MQTTUplink::isBrokerConfigured(const BrokerState& broker) const {
  if (broker.spec == nullptr) {
    return false;
  }
  if (!broker.spec->custom) {
    return true;
  }
  if (_prefs.custom_enrol) return _prefs.custom_host[0] != 0;     // knocking needs only the broker address
  return _prefs.custom_host[0] != 0 && _prefs.custom_username[0] != 0 && _prefs.custom_password[0] != 0;
}

bool MQTTUplink::isEnrolling() const { return _prefs.custom_enrol != 0 && (_prefs.enabled_mask & kCustomBit) != 0; }

const char* MQTTUplink::customPassword() const { return _prefs.custom_enrol ? UMCNET_ENROL_PASSWORD : _prefs.custom_password; }

uint8_t MQTTUplink::normalizeEnabledMask(uint8_t mask) {
  uint8_t normalized = 0;
  uint8_t count = 0;
  for (const BrokerSpec& spec : kBrokerSpecs) {
    if ((mask & spec.bit) != 0) {
      if (count >= kMaxEnabledBrokers) {
        break;
      }
      normalized |= spec.bit;
      ++count;
    }
  }
  return normalized;
}

bool MQTTUplink::hasConnectHeadroom(const BrokerState& broker) const {
  const uint8_t enabled_count = countEnabledBrokers();
  const uint8_t connected_count = countConnectedBrokers();
  const bool dual_broker_attempt = enabled_count > 1 && connected_count > 0;
  if (!dual_broker_attempt) {
    return true;
  }

  const size_t free_heap = heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  const size_t largest_heap = heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);

  if (free_heap >= kDualBrokerMinFreeHeap && largest_heap >= kDualBrokerMinLargestHeap) {
    return true;
  }

  MQTT_LOG("%s connect deferred: heap headroom low heap_free=%u heap_max=%u required_heap_free=%u "
           "required_heap_max=%u enabled=%u connected=%u",
           broker.spec != nullptr ? broker.spec->label : "-",
           static_cast<unsigned>(free_heap),
           static_cast<unsigned>(largest_heap),
           static_cast<unsigned>(kDualBrokerMinFreeHeap),
           static_cast<unsigned>(kDualBrokerMinLargestHeap),
           static_cast<unsigned>(enabled_count),
           static_cast<unsigned>(connected_count));
  return false;
}

bool MQTTUplink::preflightBroker(BrokerState& broker) const {
  if (broker.spec == nullptr) {
    return false;
  }
  if (broker.spec->custom) {
    return isBrokerConfigured(broker);
  }

  logMqttMemorySnapshot("preflight-pre", broker.spec->label);
  WiFiClientSecure client;
  client.setCACert(brokerCaCert(*broker.spec));
  client.setTimeout(kWsPreflightTimeoutMillis);
  if (!client.connect(brokerHost(broker), brokerPort(broker))) {
    MQTT_LOG("%s preflight failed: tcp/tls connect", broker.spec->label);
    client.stop();
    logMqttMemorySnapshot("preflight-failed", broker.spec->label);
    return false;
  }

  client.print("GET /mqtt HTTP/1.1\r\n"
               "Connection: Upgrade\r\n"
               "Upgrade: websocket\r\n"
               "Sec-WebSocket-Version: 13\r\n"
               "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
               "User-Agent: MeshCore-EastMesh\r\n"
               "Host: ");
  client.print(brokerHost(broker));
  client.print(":");
  client.print(brokerPort(broker));
  client.print("\r\n\r\n");

  char response[kWsPreflightResponseSize];
  size_t used = 0;
  bool header_complete = false;
  unsigned long deadline_ms = millis() + kWsPreflightTimeoutMillis;
  response[0] = 0;

  while (static_cast<long>(millis() - deadline_ms) < 0) {
    while (client.available() > 0) {
      int c = client.read();
      if (c < 0) {
        break;
      }
      if (used + 1 >= sizeof(response)) {
        response[used] = 0;
        MQTT_LOG("%s preflight failed: response header too large bytes=%u", broker.spec->label,
                 static_cast<unsigned>(used));
        client.stop();
        logMqttMemorySnapshot("preflight-failed", broker.spec->label);
        return false;
      }
      response[used++] = static_cast<char>(c);
      response[used] = 0;
      if (strstr(response, "\r\n\r\n") != nullptr) {
        header_complete = true;
        break;
      }
    }
    if (header_complete) {
      break;
    }
    if (!client.connected() && client.available() <= 0) {
      break;
    }
    delay(10);
  }

  client.stop();
  if (!header_complete) {
    MQTT_LOG("%s preflight failed: incomplete response bytes=%u", broker.spec->label, static_cast<unsigned>(used));
    logMqttMemorySnapshot("preflight-failed", broker.spec->label);
    return false;
  }

  char status_line[48];
  size_t status_len = 0;
  while (status_len + 1 < sizeof(status_line) && response[status_len] != 0 && response[status_len] != '\r' &&
         response[status_len] != '\n') {
    status_line[status_len] = response[status_len];
    ++status_len;
  }
  status_line[status_len] = 0;

  bool ok = strncmp(response, "HTTP/", 5) == 0 && strstr(status_line, " 101") != nullptr &&
            containsIgnoreCase(response, "\r\nSec-WebSocket-Accept:");
  if (!ok) {
    MQTT_LOG("%s preflight failed: status=\"%s\" accept=%d", broker.spec->label, status_line,
             containsIgnoreCase(response, "\r\nSec-WebSocket-Accept:") ? 1 : 0);
    logMqttMemorySnapshot("preflight-failed", broker.spec->label);
    return false;
  }

  MQTT_LOG("%s preflight ok: status=\"%s\"", broker.spec->label, status_line);
  logMqttMemorySnapshot("preflight-ok", broker.spec->label);
  return true;
}

void MQTTUplink::formatTopic(char* dst, size_t dst_size, const char* leaf) const {
  if (dst == nullptr || dst_size == 0) {
    return;
  }
  snprintf(dst, dst_size, "meshcore/%s/%s/%s", _prefs.iata, _device_id, leaf);
}

bool MQTTUplink::isActive() const {
  return _running && hasEnabledBroker();
}

bool MQTTUplink::sendStatusNow() {
  if (!_running || _network == nullptr || !_network->hasTimeSync() || !_network->isWifiConnected()) {
    return false;
  }

  bool any_connected = false;
  for (const BrokerState& broker : _brokers) {
    if (broker.spec != nullptr && broker.connected && broker.client != nullptr) {
      any_connected = true;
      break;
    }
  }
  if (!any_connected) {
    return false;
  }

  publishStatus(true);
  _last_status_publish = millis();
  return true;
}

void MQTTUplink::makeSafeToken(const char* input, char* output, size_t output_size) {
  if (output_size == 0) {
    return;
  }
  size_t oi = 0;
  for (size_t i = 0; input != nullptr && input[i] != 0 && oi + 1 < output_size; ++i) {
    char c = input[i];
    if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '-' || c == '_') {
      output[oi++] = c;
    } else {
      output[oi++] = '_';
    }
  }
  output[oi] = 0;
}

void MQTTUplink::bytesToHexUpper(const uint8_t* src, size_t len, char* dst, size_t dst_size) {
  if (dst_size == 0) {
    return;
  }
  size_t di = 0;
  for (size_t i = 0; i < len && di + 2 < dst_size; ++i) {
    snprintf(&dst[di], dst_size - di, "%02X", src[i]);
    di += 2;
  }
  dst[min(di, dst_size - 1)] = 0;
}

void MQTTUplink::formatIsoTimestamp(time_t ts, char* dst, size_t dst_size) {
  if (dst_size == 0) {
    return;
  }
  struct tm tm_local;
  localtime_r(&ts, &tm_local);
  strftime(dst, dst_size, "%Y-%m-%dT%H:%M:%S", &tm_local);
  size_t len = strlen(dst);
  if (len + 8 < dst_size) {
    memcpy(&dst[len], ".000000", 8);
  }
}

void MQTTUplink::escapeJsonString(const char* input, char* output, size_t output_size) {
  if (output_size == 0) {
    return;
  }

  size_t oi = 0;
  for (size_t i = 0; input != nullptr && input[i] != 0 && oi + 1 < output_size; ++i) {
    char c = input[i];
    const char* escape = nullptr;
    switch (c) {
      case '\"':
        escape = "\\\"";
        break;
      case '\\':
        escape = "\\\\";
        break;
      case '\n':
        escape = "\\n";
        break;
      case '\r':
        escape = "\\r";
        break;
      case '\t':
        escape = "\\t";
        break;
      default:
        break;
    }

    if (escape != nullptr) {
      for (size_t j = 0; escape[j] != 0 && oi + 1 < output_size; ++j) {
        output[oi++] = escape[j];
      }
      continue;
    }

    unsigned char uc = static_cast<unsigned char>(c);
    if (uc < 0x20) {
      output[oi++] = '_';
      continue;
    }
    output[oi++] = c;
  }
  output[oi] = 0;
}

void MQTTUplink::refreshIdentityStrings() {
  bytesToHexUpper(_identity->pub_key, PUB_KEY_SIZE, _device_id, sizeof(_device_id));
  for (BrokerState& broker : _brokers) {
    refreshBrokerIdentity(broker);
  }
}

void MQTTUplink::refreshBrokerIdentity(BrokerState& broker) {
  if (broker.spec == nullptr) {
    return;
  }
  if (broker.spec->custom) {
    StrHelper::strncpy(broker.username, _prefs.custom_enrol ? UMCNET_ENROL_USER : _prefs.custom_username, sizeof(broker.username));
  } else {
    snprintf(broker.username, sizeof(broker.username), "v1_%s", _device_id);
  }
  if (broker.spec->custom && _prefs.custom_enrol) snprintf(broker.client_id, sizeof(broker.client_id), "umc-enrol-%.12s", _device_id);
  else snprintf(broker.client_id, sizeof(broker.client_id), "mqtt_%s-%.6s", broker.spec->key, _device_id);
  formatTopic(broker.status_topic, sizeof(broker.status_topic), "status");
}

void MQTTUplink::refreshBrokerState(BrokerState& broker) {
  char safe_name[40];
  makeSafeToken(board.getManufacturerName(), safe_name, sizeof(safe_name));
  char origin[80];
  const char* node_name = (_node_name != nullptr && _node_name[0] != 0) ? _node_name : _device_id;
  escapeJsonString(node_name, origin, sizeof(origin));
  char client_version[96];
  snprintf(client_version, sizeof(client_version), "%s", CLIENT_VERSION);
  char boot_field[40];
  boot_field[0] = 0;
  if (broker.spec != nullptr && broker.spec->custom) {   // boot_id goes to the operator's own broker only
    char boot_hex[17];
    umcboot::toHex(umcboot::bootId(), boot_hex);
    snprintf(boot_field, sizeof(boot_field), ",\"boot_id\":\"%s\"", boot_hex);
  }
  char radio_info[48];
  snprintf(radio_info, sizeof(radio_info), "%.6f,%.1f,%u,%u", static_cast<double>(_last_status.radio_freq),
           static_cast<double>(_last_status.radio_bw), _last_status.radio_sf, _last_status.radio_cr);

  char ts[32];
  formatIsoTimestamp(time(nullptr), ts, sizeof(ts));
  snprintf(broker.offline_payload, sizeof(broker.offline_payload),
           "{\"status\":\"offline\",\"timestamp\":\"%s\",\"origin\":\"%s\",\"origin_id\":\"%s\",\"model\":\"%s\","
           "\"firmware_version\":\"%s\",\"radio\":\"%s\",\"client_version\":\"%s\",\"repeat\":\"%s\"%s}",
           ts, origin, _device_id, safe_name, FIRMWARE_VERSION, radio_info, client_version,
           _last_status.repeat_enabled ? "on" : "off", boot_field);
}

bool MQTTUplink::refreshToken(BrokerState& broker) {
  if (broker.spec != nullptr && broker.spec->custom) {
    broker.token_expires_at = 0;
    return true;
  }

  time_t now = time(nullptr);
  if (now < kMinSaneEpoch) {
    MQTT_LOG("%s token skipped: clock not ready (%lu)", broker.spec->label, static_cast<unsigned long>(now));
    return false;
  }

  if (broker.token == nullptr) {
    broker.token = allocScratchBuffer(kBrokerTokenSize);
    if (broker.token == nullptr) {
      MQTT_LOG("%s token alloc failed", broker.spec->label);
      return false;
    }
  }

  time_t ttl = broker.spec->token_ttl_secs != 0 ? static_cast<time_t>(broker.spec->token_ttl_secs) : kTokenLifetimeSecs;
  time_t expires_at = now + ttl;
  const char* owner = _prefs.owner_public_key[0] ? _prefs.owner_public_key : nullptr;
  const char* email = _prefs.owner_email[0] ? _prefs.owner_email : nullptr;
  if (!JWTHelper::createAuthToken(*_identity, brokerHost(broker), now, expires_at, broker.token, kBrokerTokenSize,
                                  owner, email)) {
    freeScratchBuffer(broker.token);
    broker.token = nullptr;
    MQTT_LOG("%s token creation failed", broker.spec->label);
    return false;
  }
  broker.token_expires_at = expires_at;
  MQTT_LOG("%s token ready exp=%lu ttl=%ld owner=%s email=%s", broker.spec->label,
           static_cast<unsigned long>(expires_at), static_cast<long>(ttl),
           owner != nullptr ? "yes" : "no", email != nullptr ? "yes" : "no");
  return true;
}

void MQTTUplink::destroyBroker(BrokerState& broker, bool reset_retry_state) {
  bool had_runtime_state = broker.client != nullptr || broker.token != nullptr || broker.connected || broker.started ||
                           broker.connect_announced || broker.reconnect_pending || broker.next_connect_attempt != 0 ||
                           broker.last_connect_attempt != 0 || broker.reconnect_failures != 0 ||
                           broker.token_expires_at != 0;
  if (!had_runtime_state) {
    return;
  }
  logMqttMemorySnapshot("destroy-pre", broker.spec != nullptr ? broker.spec->label : nullptr);
  if (broker.client != nullptr) {
    if (broker.started) {
      MQTT_LOG("%s stop broker client", broker.spec->label);
      esp_err_t stop_rc = esp_mqtt_client_stop(broker.client);
      MQTT_LOG("%s stop broker client rc=0x%x", broker.spec->label, stop_rc);
      if (heap_caps_check_integrity_all(true)) {
        MQTT_LOG("%s destroy broker client", broker.spec->label);
        esp_err_t destroy_rc = esp_mqtt_client_destroy(broker.client);
        MQTT_LOG("%s destroy broker client rc=0x%x", broker.spec->label, destroy_rc);
      } else {
        // Avoid freeing through esp-mqtt after the IDF 4.4 WSS transport has already poisoned the heap.
        _abandoned_client_count++;
        MQTT_LOG("%s abandon stopped broker client: heap corrupt", broker.spec->label);
      }
    } else {
      if (heap_caps_check_integrity_all(true)) {
        MQTT_LOG("%s destroy broker client", broker.spec->label);
        esp_err_t destroy_rc = esp_mqtt_client_destroy(broker.client);
        MQTT_LOG("%s destroy broker client rc=0x%x", broker.spec->label, destroy_rc);
      } else {
        _abandoned_client_count++;
        MQTT_LOG("%s abandon broker client: heap corrupt", broker.spec->label);
      }
    }
    broker.client = nullptr;
  }
  freeScratchBuffer(broker.token);
  broker.token = nullptr;
  broker.connected = false;
  broker.started = false;
  broker.connect_announced = false;
  broker.connected_since_ms = 0;
  broker.token_expires_at = 0;
  if (reset_retry_state) {
    broker.reconnect_pending = false;
    broker.next_connect_attempt = 0;
    broker.reconnect_failures = 0;
    broker.last_connect_attempt = 0;
  }
  logMqttMemorySnapshot("destroy-post", broker.spec != nullptr ? broker.spec->label : nullptr);
}

bool MQTTUplink::queuePublish(BrokerState& broker, const char* topic, const char* payload, bool retain) {
  if (broker.client == nullptr || !broker.connected) {
    return false;
  }
  if (broker.spec->custom && _prefs.custom_enrol && strcmp(topic, umcenrol::kTopicHello) != 0) {
    return false;                                   // knocking: the enrol account may only send its request
  }
  MQTT_LOG("%s publish topic=%s retain=%d bytes=%u", broker.spec->label, topic, retain ? 1 : 0,
           static_cast<unsigned>(strlen(payload)));
  int enqueue_rc = esp_mqtt_client_enqueue(broker.client, topic, payload, 0, 1, retain, true);
  MQTT_LOG("%s enqueue topic=%s rc=%d connected=%d", broker.spec->label, topic, enqueue_rc, broker.connected ? 1 : 0);
  return enqueue_rc >= 0;
}

int MQTTUplink::buildStatusJson(char* buffer, size_t buffer_size, bool online, bool custom) const {
  char ts[32];
  formatIsoTimestamp(time(nullptr), ts, sizeof(ts));
  char model[48];
  makeSafeToken(board.getManufacturerName(), model, sizeof(model));
  char origin[80];
  const char* node_name = (_node_name != nullptr && _node_name[0] != 0) ? _node_name : _device_id;
  escapeJsonString(node_name, origin, sizeof(origin));
  char client_version[96];
  snprintf(client_version, sizeof(client_version), "%s", CLIENT_VERSION);
  // boot_id and the advert counters are for the operator's own (custom) broker; public brokers get the standard fields only
  char boot_field[40];
  char advert_fields[224];
  boot_field[0] = 0;
  advert_fields[0] = 0;
  if (custom) {
    char boot_hex[17];
    umcboot::toHex(umcboot::bootId(), boot_hex);
    snprintf(boot_field, sizeof(boot_field), ",\"boot_id\":\"%s\"", boot_hex);
    // Also in stats, custom broker only: why this boot happened ("reset"), how long the run before it lasted
    // ("prev_up", 0 when unknown), lifetime restarts and abnormal restarts, and the Wi-Fi signal ("rssi", 0 when
    // not connected). The dashboard uses them to tell a power cut from a crash or a watchdog.
    snprintf(advert_fields, sizeof(advert_fields),
             ",\"advert_drop\":%lu,\"advert_skip\":%lu,\"reset\":\"%s\",\"prev_up\":%lu,\"boots\":%lu,\"crashes\":%lu,\"rssi\":%d",
             static_cast<unsigned long>(_advert.dropped()), static_cast<unsigned long>(_advert.skipped),
             umc_health.resetReason(), static_cast<unsigned long>(umc_health.prevRunSecs()),
             static_cast<unsigned long>(umc_health.boots()), static_cast<unsigned long>(umc_health.crashes()),
             WiFi.status() == WL_CONNECTED ? WiFi.RSSI() : 0);
  }
  char radio_info[48];
  snprintf(radio_info, sizeof(radio_info), "%.6f,%.1f,%u,%u", static_cast<double>(_last_status.radio_freq),
           static_cast<double>(_last_status.radio_bw), _last_status.radio_sf, _last_status.radio_cr);
  return snprintf(buffer, buffer_size,
                  "{\"status\":\"%s\",\"timestamp\":\"%s\",\"origin\":\"%s\",\"origin_id\":\"%s\","
                  "\"model\":\"%s\",\"firmware_version\":\"%s\",\"radio\":\"%s\",\"client_version\":\"%s\","
                  "\"repeat\":\"%s\"%s,\"stats\":{\"battery_mv\":%d,\"uptime_secs\":%lu,\"errors\":%u,\"queue_len\":%u,"
                  "\"noise_floor\":%d,\"tx_air_secs\":%lu,\"rx_air_secs\":%lu,\"recv_errors\":%lu,"
                  "\"packets_sent\":%lu,\"packets_received\":%lu%s}}",
                  online ? "online" : "offline", ts, origin, _device_id, model, FIRMWARE_VERSION, radio_info, client_version,
                  _last_status.repeat_enabled ? "on" : "off", boot_field, _last_status.battery_mv,
                  static_cast<unsigned long>(_last_status.uptime_secs), _last_status.error_flags, _last_status.queue_len,
                  _last_status.noise_floor, static_cast<unsigned long>(_last_status.tx_air_secs),
                  static_cast<unsigned long>(_last_status.rx_air_secs),
                  static_cast<unsigned long>(_last_status.recv_errors),
                  static_cast<unsigned long>(_last_status.packets_sent),
                  static_cast<unsigned long>(_last_status.packets_received), advert_fields);
}

int MQTTUplink::buildPacketJson(char* buffer, size_t buffer_size, const mesh::Packet& packet, bool is_tx, int rssi,
                                float snr, int score, int duration) const {
  uint8_t raw[256];
  int raw_len = packet.writeTo(raw);
  char* raw_hex = allocScratchBuffer(520);
  if (raw_hex == nullptr) {
    return -1;
  }
  bytesToHexUpper(raw, raw_len, raw_hex, 520);

  uint8_t packet_hash[MAX_HASH_SIZE];
  packet.calculatePacketHash(packet_hash);
  char hash_hex[(MAX_HASH_SIZE * 2) + 1];
  bytesToHexUpper(packet_hash, MAX_HASH_SIZE, hash_hex, sizeof(hash_hex));

  time_t now = time(nullptr);
  char ts[32];
  formatIsoTimestamp(now, ts, sizeof(ts));
  struct tm tm_utc;
  gmtime_r(&now, &tm_utc);
  char time_only[16];
  char date_only[16];
  strftime(time_only, sizeof(time_only), "%H:%M:%S", &tm_utc);
  strftime(date_only, sizeof(date_only), "%d/%m/%Y", &tm_utc);
  char origin[80];
  const char* node_name = (_node_name != nullptr && _node_name[0] != 0) ? _node_name : _device_id;
  escapeJsonString(node_name, origin, sizeof(origin));
  if (packet.isRouteDirect() && packet.path_len > 0) {
    char path_info[128];
    snprintf(path_info, sizeof(path_info), "path_%dx%d_%db", (int)packet.getPathHashCount(),
             (int)packet.getPathHashSize(), (int)packet.getPathByteLen());
    int len;
    if (score >= 0) {
      len = snprintf(buffer, buffer_size,
                     "{\"origin\":\"%s\",\"origin_id\":\"%s\",\"timestamp\":\"%s\",\"type\":\"PACKET\","
                     "\"direction\":\"%s\",\"time\":\"%s\",\"date\":\"%s\",\"len\":\"%d\",\"packet_type\":\"%u\","
                     "\"route\":\"D\",\"payload_len\":\"%u\",\"raw\":\"%s\",\"SNR\":\"%.1f\",\"RSSI\":\"%d\","
                     "\"score\":\"%d\",\"duration\":\"%d\",\"hash\":\"%s\",\"path\":\"%s\"}",
                     origin, _device_id, ts, is_tx ? "tx" : "rx", time_only, date_only, raw_len,
                     packet.getPayloadType(), packet.payload_len, raw_hex, snr, rssi, score, duration, hash_hex,
                     path_info);
    } else {
      len = snprintf(buffer, buffer_size,
                     "{\"origin\":\"%s\",\"origin_id\":\"%s\",\"timestamp\":\"%s\",\"type\":\"PACKET\","
                     "\"direction\":\"%s\",\"time\":\"%s\",\"date\":\"%s\",\"len\":\"%d\",\"packet_type\":\"%u\","
                     "\"route\":\"D\",\"payload_len\":\"%u\",\"raw\":\"%s\",\"SNR\":\"%.1f\",\"RSSI\":\"%d\","
                     "\"hash\":\"%s\",\"path\":\"%s\"}",
                     origin, _device_id, ts, is_tx ? "tx" : "rx", time_only, date_only, raw_len,
                     packet.getPayloadType(), packet.payload_len, raw_hex, snr, rssi, hash_hex, path_info);
    }
    freeScratchBuffer(raw_hex);
    return len;
  }

  int len;
  if (score >= 0) {
    len = snprintf(buffer, buffer_size,
                   "{\"origin\":\"%s\",\"origin_id\":\"%s\",\"timestamp\":\"%s\",\"type\":\"PACKET\","
                   "\"direction\":\"%s\",\"time\":\"%s\",\"date\":\"%s\",\"len\":\"%d\",\"packet_type\":\"%u\","
                   "\"route\":\"F\",\"payload_len\":\"%u\",\"raw\":\"%s\",\"SNR\":\"%.1f\",\"RSSI\":\"%d\","
                   "\"score\":\"%d\",\"duration\":\"%d\",\"hash\":\"%s\"}",
                   origin, _device_id, ts, is_tx ? "tx" : "rx", time_only, date_only, raw_len,
                   packet.getPayloadType(), packet.payload_len, raw_hex, snr, rssi, score, duration, hash_hex);
  } else {
    len = snprintf(buffer, buffer_size,
                   "{\"origin\":\"%s\",\"origin_id\":\"%s\",\"timestamp\":\"%s\",\"type\":\"PACKET\","
                   "\"direction\":\"%s\",\"time\":\"%s\",\"date\":\"%s\",\"len\":\"%d\",\"packet_type\":\"%u\","
                   "\"route\":\"F\",\"payload_len\":\"%u\",\"raw\":\"%s\",\"SNR\":\"%.1f\",\"RSSI\":\"%d\","
                   "\"hash\":\"%s\"}",
                   origin, _device_id, ts, is_tx ? "tx" : "rx", time_only, date_only, raw_len,
                   packet.getPayloadType(), packet.payload_len, raw_hex, snr, rssi, hash_hex);
  }
  freeScratchBuffer(raw_hex);
  return len;
}

int MQTTUplink::buildRawJson(char* buffer, size_t buffer_size, const mesh::Packet& packet, bool is_tx, int rssi,
                             float snr) const {
  (void)is_tx;
  (void)rssi;
  (void)snr;
  uint8_t raw[256];
  int raw_len = packet.writeTo(raw);
  char* raw_hex = allocScratchBuffer(520);
  if (raw_hex == nullptr) {
    return -1;
  }
  bytesToHexUpper(raw, raw_len, raw_hex, 520);
  char ts[32];
  formatIsoTimestamp(time(nullptr), ts, sizeof(ts));
  char origin[80];
  const char* node_name = (_node_name != nullptr && _node_name[0] != 0) ? _node_name : _device_id;
  escapeJsonString(node_name, origin, sizeof(origin));

  int len = snprintf(buffer, buffer_size,
                     "{\"origin\":\"%s\",\"origin_id\":\"%s\",\"timestamp\":\"%s\",\"type\":\"RAW\",\"data\":\"%s\"}",
                     origin, _device_id, ts, raw_hex);
  freeScratchBuffer(raw_hex);
  return len;
}

void MQTTUplink::publishBrokerStatus(BrokerState& broker, bool online) {
  char* payload = allocScratchBuffer(768);
  if (payload == nullptr) {
    return;
  }
  int len = buildStatusJson(payload, 768, online, broker.spec != nullptr && broker.spec->custom);
  if (len > 0 && static_cast<size_t>(len) < 768) {
    queuePublish(broker, broker.status_topic, payload, true);
  }
  freeScratchBuffer(payload);
}

void MQTTUplink::publishStatus(bool online) {
  logMqttMemorySnapshot(online ? "status-pre" : "status-offline-pre");
  char* payload = allocScratchBuffer(768);
  if (payload == nullptr) {
    return;
  }
  // two passes: the standard message for public brokers, then the one with boot_id and advert counters for custom ones
  for (int pass = 0; pass < 2; pass++) {
    const bool custom = pass == 1;
    int len = buildStatusJson(payload, 768, online, custom);
    if (len <= 0 || static_cast<size_t>(len) >= 768) {
      continue;
    }
    for (BrokerState& broker : _brokers) {
      if (broker.spec != nullptr && (broker.spec->custom != 0) == custom) {
        queuePublish(broker, broker.status_topic, payload, true);
      }
    }
  }
  freeScratchBuffer(payload);
  logMqttMemorySnapshot(online ? "status-post" : "status-offline-post");
}

void MQTTUplink::scheduleBrokerRetry(BrokerState& broker, unsigned long now_ms, bool count_failure) {
  if (count_failure && broker.reconnect_failures < 10) {
    broker.reconnect_failures++;
  }
  broker.reconnect_pending = true;
  broker.next_connect_attempt = now_ms + getBrokerRetryDelayMillis(broker.reconnect_failures);
  MQTT_LOG("%s reconnect in %lu ms (failures=%u)", broker.spec != nullptr ? broker.spec->label : "-",
           getBrokerRetryDelayMillis(broker.reconnect_failures),
           static_cast<unsigned>(broker.reconnect_failures));
}

void MQTTUplink::handleMqttEvent(void* handler_args, esp_event_base_t, int32_t event_id, void* event_data) {
  auto* broker = static_cast<BrokerState*>(handler_args);
  if (broker == nullptr) {
    return;
  }
  auto* event = static_cast<esp_mqtt_event_handle_t>(event_data);
  unsigned long now_ms = millis();
  unsigned long connected_for_ms = broker->connected_since_ms != 0 ? (now_ms - broker->connected_since_ms) : 0;

  switch (event_id) {
    case MQTT_EVENT_CONNECTED:
      broker->connected = true;
      broker->reconnect_pending = false;
      broker->next_connect_attempt = 0;
      broker->reconnect_failures = 0;
      broker->connected_since_ms = now_ms;
      if (_self != nullptr && broker->spec->custom) _self->_auth_refusals = 0;
      MQTT_LOG("%s connected", broker->spec->label);
      logMqttMemorySnapshot("connected", broker->spec->label);
      if (_self != nullptr && broker->spec->custom && _self->_prefs.custom_enrol && broker->client != nullptr) {
        char topic[100];                                  // the answer to our request, encrypted to this repeater's key
        snprintf(topic, sizeof(topic), "umcnet/v1/enrol/grant/%s", _self->_device_id);
        esp_mqtt_client_subscribe(broker->client, topic, 1);
        _self->_enrol_next_hello = 0;                     // send the request at once
        MQTT_LOG("%s knocking: subscribed to %s", broker->spec->label, topic);
        break;
      }
      if (_self != nullptr && broker->spec->custom && _self->_prefs.custom_bridge && broker->client != nullptr) {
        char topic[40];                                   // every repeater's raw packets in this area
        snprintf(topic, sizeof(topic), "meshcore/%s/+/raw", _self->_prefs.iata);
        esp_mqtt_client_subscribe(broker->client, topic, 0);
        MQTT_LOG("%s subscribed to %s", broker->spec->label, topic);
      }
      if (_self != nullptr && broker->spec->custom && _self->_prefs.custom_control && _self->_prefs.control_key[0] != 0 && broker->client != nullptr) {
        char topic[120];                                  // commands for this repeater only
        snprintf(topic, sizeof(topic), "umcnet/v1/%s/dev/%s/cmd", _self->_prefs.iata, _self->_device_id);
        esp_mqtt_client_subscribe(broker->client, topic, 0);
        MQTT_LOG("%s subscribed to %s", broker->spec->label, topic);
      }
      break;
    case MQTT_EVENT_DATA:
      if (_self != nullptr && broker->spec->custom && event != nullptr) {
        _self->onNetMessage(event->topic, event->topic_len, event->data, event->data_len, event->current_data_offset,
                            event->total_data_len);
      }
      break;
    case MQTT_EVENT_DISCONNECTED:
      broker->connected = false;
      broker->connected_since_ms = 0;
      MQTT_LOG("%s disconnected wifi_status=%d rssi=%d connected_for_ms=%lu", broker->spec->label,
               static_cast<int>(WiFi.status()), WiFi.RSSI(), connected_for_ms);
      logMqttMemorySnapshot("disconnected", broker->spec->label);
      if (!broker->reconnect_pending) {
        scheduleBrokerRetry(*broker, now_ms, true);
      }
      break;
    case MQTT_EVENT_ERROR:
      broker->connected = false;
      broker->connected_since_ms = 0;
      if (event != nullptr && event->error_handle != nullptr) {
        MQTT_LOG("%s error type=%d tls_esp=0x%x tls_stack=0x%x cert_flags=0x%x sock_errno=%d conn_refused=%d "
                 "connected_for_ms=%lu",
                 broker->spec->label, event->error_handle->error_type, event->error_handle->esp_tls_last_esp_err,
                 event->error_handle->esp_tls_stack_err, event->error_handle->esp_tls_cert_verify_flags,
                 event->error_handle->esp_transport_sock_errno, event->error_handle->connect_return_code,
                 connected_for_ms);
      } else {
        MQTT_LOG("%s error event connected_for_ms=%lu", broker->spec->label, connected_for_ms);
      }
      MQTT_LOG("%s wifi_status=%d rssi=%d", broker->spec->label, static_cast<int>(WiFi.status()), WiFi.RSSI());
      logMqttMemorySnapshot("error", broker->spec->label);
      // The account we saved is no longer accepted (removed on the dashboard, or its password was changed).
      // Retrying it forever would leave the repeater off the network with nothing to approve, so after a few
      // refusals forget it and knock again: it then shows up on the dashboard as a repeater asking to join.
      if (_self != nullptr && broker->spec->custom && !_self->_prefs.custom_enrol && event != nullptr &&
          event->error_handle != nullptr && event->error_handle->error_type == MQTT_ERROR_TYPE_CONNECTION_REFUSED &&
          (event->error_handle->connect_return_code == MQTT_CONNECTION_REFUSE_BAD_USERNAME ||
           event->error_handle->connect_return_code == MQTT_CONNECTION_REFUSE_NOT_AUTHORIZED)) {
        if (_self->_auth_refusals < 250) _self->_auth_refusals++;
        MQTT_LOG("%s refused our account (%u in a row)", broker->spec->label, (unsigned)_self->_auth_refusals);
        if (_self->_auth_refusals >= 3) _self->_rejoin_wanted = true;       // done on the loop task, not here
      }
      if (!broker->reconnect_pending) {
        scheduleBrokerRetry(*broker, now_ms, true);
      }
      break;
    case MQTT_EVENT_BEFORE_CONNECT:
      MQTT_LOG("%s before connect", broker->spec->label);
      logMqttMemorySnapshot("before-connect", broker->spec->label);
      break;
    default:
      break;
  }
}

void MQTTUplink::pauseForUpdate(bool pause) {
  _ota_pause_since = millis();
  _ota_pause = pause;
}

void MQTTUplink::ensureBroker(BrokerState& broker, bool allow_new_connect) {
  if (broker.spec == nullptr) {
    return;
  }
  if (_ota_pause) {
    if (millis() - _ota_pause_since > 240000UL) {
      _ota_pause = false;                          // never stay away: a stuck update must not leave the repeater off the network
    } else {
      if (broker.client != nullptr || broker.connected) destroyBroker(broker);
      return;
    }
  }
  bool enabled = (_prefs.enabled_mask & broker.spec->bit) != 0;
  // a repeater that is only knocking has no area yet: the approval brings it
  bool iata_configured = !isUnsetIataValue(_prefs.iata) || (broker.spec->custom && _prefs.custom_enrol);
  if (!enabled || !iata_configured || !isBrokerConfigured(broker)) {
    if (broker.client != nullptr || broker.token != nullptr || broker.connected || broker.connect_announced ||
        broker.reconnect_pending || broker.next_connect_attempt != 0 || broker.last_connect_attempt != 0 ||
        broker.reconnect_failures != 0 || broker.token_expires_at != 0) {
      destroyBroker(broker);
    }
    return;
  }

  if (_network == nullptr || !_network->hasTimeSync() || !_network->isWifiConnected()) {
    return;
  }

  time_t now = time(nullptr);
  unsigned long now_ms = millis();
  if (!broker.spec->custom && broker.client != nullptr && broker.token_expires_at > 0 &&
      now + kTokenRefreshSlackSecs >= broker.token_expires_at) {
    _token_refresh_count++;
    _token_refresh_active_until_ms = now_ms + kTokenRefreshEventWindowMs;
    MQTT_LOG("%s token refresh reconnect count=%lu", broker.spec->label,
             static_cast<unsigned long>(_token_refresh_count));
    destroyBroker(broker, false);
  }

  if (broker.client != nullptr) {
    if (broker.connected) {
      return;
    }
    if (!broker.reconnect_pending || now_ms < broker.next_connect_attempt) {
      return;
    }
    if (!allow_new_connect) {
      return;
    }
    broker.last_connect_attempt = now_ms;
    broker.reconnect_pending = false;
    if (!preflightBroker(broker)) {
      scheduleBrokerRetry(broker, now_ms, true);
      return;
    }
    MQTT_LOG("%s mqtt reconnect requested", broker.spec->label);
    logMqttMemorySnapshot("reconnect-pre", broker.spec->label);
    esp_err_t reconnect_rc = esp_mqtt_client_reconnect(broker.client);
    if (reconnect_rc != ESP_OK) {
      MQTT_LOG("%s mqtt reconnect failed rc=0x%x", broker.spec->label, reconnect_rc);
      logMqttMemorySnapshot("reconnect-failed", broker.spec->label);
      scheduleBrokerRetry(broker, now_ms, true);
    } else {
      logMqttMemorySnapshot("reconnect-requested", broker.spec->label);
    }
    return;
  }

  if (broker.next_connect_attempt != 0 && now_ms < broker.next_connect_attempt) {
    return;
  }
  if (!allow_new_connect) {
    return;
  }
  if (!hasConnectHeadroom(broker)) {
    broker.reconnect_pending = true;
    broker.next_connect_attempt = now_ms + kHeapHeadroomRetryMillis;
    return;
  }
  broker.last_connect_attempt = now_ms;
  broker.reconnect_pending = false;

  if (!preflightBroker(broker)) {
    scheduleBrokerRetry(broker, now_ms, true);
    return;
  }

  if (!refreshToken(broker)) {
    broker.reconnect_pending = true;
    broker.next_connect_attempt = now_ms + kBrokerRetryBaseMillis;
    return;
  }

  refreshBrokerState(broker);
  const char* uri = brokerUsesWss(broker) ? brokerUri(broker) : nullptr;
  MQTT_LOG("%s mqtt init host=%s port=%u transport=%s path=%s uri=%s client_id=%s", broker.spec->label, brokerHost(broker),
           static_cast<unsigned>(brokerPort(broker)), brokerUsesWss(broker) ? "wss" : "tcp",
           brokerUsesWss(broker) ? "/mqtt" : "-", uri != nullptr ? uri : "-", broker.client_id);
  logMqttMemorySnapshot("init-pre", broker.spec->label);
  esp_mqtt_client_config_t cfg = {};
#if ESP_IDF_VERSION_MAJOR >= 5
  if (brokerUsesWss(broker)) {
    cfg.broker.address.uri = uri;
  } else {
    cfg.broker.address.hostname = brokerHost(broker);
    cfg.broker.address.port = brokerPort(broker);
    cfg.broker.address.transport = MQTT_TRANSPORT_OVER_TCP;
  }
  if (broker.spec->custom) {
    cfg.credentials.authentication.password = customPassword();
    if (brokerUsesWss(broker)) {
#if defined(MQTT_USE_CRT_BUNDLE)
      cfg.broker.verification.crt_bundle_attach = MQTT_CRT_BUNDLE_ATTACH;
#endif
    }
  } else {
#if defined(MQTT_USE_CRT_BUNDLE)
    cfg.broker.verification.crt_bundle_attach = MQTT_CRT_BUNDLE_ATTACH;
#else
    cfg.broker.verification.certificate = brokerCaCert(*broker.spec);
#endif
    cfg.credentials.authentication.password = broker.token;
  }
  cfg.credentials.username = broker.username;
  cfg.credentials.client_id = broker.client_id;
  cfg.session.keepalive = 30;
  if (!(broker.spec->custom && _prefs.custom_enrol)) {      // the enrol account may not publish a status
    cfg.session.last_will.topic = broker.status_topic;
    cfg.session.last_will.msg = broker.offline_payload;
    cfg.session.last_will.qos = 1;
    cfg.session.last_will.retain = 1;
  }
  cfg.network.reconnect_timeout_ms = 10000;
  cfg.network.timeout_ms = 10000;
  cfg.network.disable_auto_reconnect = true;
  cfg.buffer.size = 768;
  cfg.buffer.out_size = 1280;
#else
  if (brokerUsesWss(broker)) {
    cfg.uri = uri;
  } else {
    cfg.host = brokerHost(broker);
    cfg.port = brokerPort(broker);
    cfg.transport = MQTT_TRANSPORT_OVER_TCP;
  }
  cfg.username = broker.username;
  cfg.password = broker.spec->custom ? customPassword() : broker.token;
  cfg.client_id = broker.client_id;
  cfg.keepalive = 30;
  cfg.buffer_size = 768;
  cfg.out_buffer_size = 1280;
  cfg.reconnect_timeout_ms = 10000;
  cfg.network_timeout_ms = 10000;
  cfg.disable_auto_reconnect = true;
  if (broker.spec->custom && brokerUsesWss(broker)) {
#if defined(MQTT_USE_CRT_BUNDLE)
    cfg.crt_bundle_attach = MQTT_CRT_BUNDLE_ATTACH;
#endif
  }
  if (!broker.spec->custom) {
#if defined(MQTT_USE_CRT_BUNDLE)
    cfg.crt_bundle_attach = MQTT_CRT_BUNDLE_ATTACH;
#else
    cfg.cert_pem = brokerCaCert(*broker.spec);
#endif
  }
  cfg.lwt_topic = broker.status_topic;
  cfg.lwt_msg = broker.offline_payload;
  cfg.lwt_qos = 1;
  cfg.lwt_retain = 1;
#endif

  broker.client = esp_mqtt_client_init(&cfg);
  if (broker.client == nullptr) {
    MQTT_LOG("%s mqtt init failed", broker.spec->label);
    logMqttMemorySnapshot("init-failed", broker.spec->label);
    return;
  }
  logMqttMemorySnapshot("init-post", broker.spec->label);

  esp_mqtt_client_register_event(broker.client, MQTT_EVENT_ANY, &MQTTUplink::handleMqttEvent, &broker);
  if (esp_mqtt_client_start(broker.client) != ESP_OK) {
    MQTT_LOG("%s mqtt start failed", broker.spec->label);
    logMqttMemorySnapshot("start-failed", broker.spec->label);
    broker.reconnect_pending = true;
    broker.next_connect_attempt = now_ms + kBrokerRetryBaseMillis;
    destroyBroker(broker, false);
  } else {
    broker.started = true;
    MQTT_LOG("%s mqtt start requested", broker.spec->label);
    logMqttMemorySnapshot("start-requested", broker.spec->label);
  }
}

void MQTTUplink::begin(FILESYSTEM* fs) {
  umcboot::bootId();   // fixed before the MQTT task starts, so status and telemetry agree
  _fs = fs;
  MQTTPrefsStore::load(_fs, _prefs);
  uint8_t normalized_mask = normalizeEnabledMask(_prefs.enabled_mask & kBrokerMask);
  if (normalized_mask != _prefs.enabled_mask) {
    _prefs.enabled_mask = normalized_mask;
    savePrefs();
  }
  refreshIdentityStrings();
  _running = true;
  _last_status_publish = millis();
  MQTT_LOG("begin iata=%s enabled_mask=0x%02X", _prefs.iata, _prefs.enabled_mask);
}

void MQTTUplink::end() {
  MQTT_LOG("end");
  publishStatus(false);
  for (BrokerState& broker : _brokers) {
    destroyBroker(broker);
  }
  _running = false;
}

void MQTTUplink::loop(const MQTTStatusSnapshot& snapshot) {
  if (!_running) {
    return;
  }
  drainNet();
  drainControl();
  drainGrant();
  if (_rejoin_wanted) { _rejoin_wanted = false; startKnocking(); }
  enrolTick();

  _last_status = snapshot;

  BrokerState* active_connecting_broker = nullptr;
  for (BrokerState& broker : _brokers) {
    if (broker.client != nullptr && !broker.connected && !broker.reconnect_pending) {
      active_connecting_broker = &broker;
      break;
    }
  }

  bool connect_started = false;
  for (BrokerState& broker : _brokers) {
    bool allow_new_connect = active_connecting_broker == nullptr && !connect_started;
    ensureBroker(broker, allow_new_connect);
    if (active_connecting_broker == nullptr && broker.client != nullptr && !broker.connected && !broker.reconnect_pending) {
      connect_started = true;
    }
    if (broker.connected && !broker.connect_announced) {
      publishBrokerStatus(broker, true);
      broker.connect_announced = true;
      _last_status_publish = millis();
    } else if (!broker.connected) {
      broker.connect_announced = false;
    }
  }

  if (_prefs.status_enabled && hasEnabledBroker() && _network != nullptr && _network->hasTimeSync() &&
      millis() - _last_status_publish >= _prefs.status_interval_ms) {
    publishStatus(true);
    _last_status_publish = millis();
  }
}

void MQTTUplink::publishPacket(const mesh::Packet& packet, bool is_tx, int rssi, float snr, int score, int duration) {
  if (!_running || _network == nullptr || !_network->hasTimeSync() || !_network->isWifiConnected() || !hasEnabledBroker() ||
      !_prefs.packets_enabled) {
    return;
  }
  if (is_tx && !_prefs.tx_enabled) {
    return;
  }
  // heard adverts: drop corrupted ones (our own are not checked). Checked only here, at publish time, and
  // at most a few a second. A good signature means "well formed", not "trusted".
  if (!is_tx && packet.getPayloadType() == PAYLOAD_TYPE_ADVERT && !_prefs.advert_verify_off) {
    static_assert(umcadv::kPubKey == PUB_KEY_SIZE && umcadv::kSig == SIGNATURE_SIZE &&
                  umcadv::kMaxAppData == MAX_ADVERT_DATA_SIZE, "UmcAdvertVerify.h constants must match the protocol");
    auto verify = [](const uint8_t* pub, const uint8_t* sig, const uint8_t* msg, int n) {
      mesh::Identity id(pub);
      return id.verify(sig, msg, n);
    };
    static_assert(umcadv::VerdictCache::kHash == MAX_HASH_SIZE, "advert verdict cache hash size must match the packet hash");
    uint8_t hash[MAX_HASH_SIZE];
    packet.calculatePacketHash(hash);   // repeats of an advert are not checked again (see UmcAdvertVerify.h)
    if (!umcadv::shouldPublish(_advert, _advert_budget, _advert_cache, millis(), hash, packet.payload, packet.payload_len, verify)) {
      MQTT_LOG("advert dropped (drops=%lu skipped=%lu)", static_cast<unsigned long>(_advert.dropped()),
               static_cast<unsigned long>(_advert.skipped));
      return;
    }
  }
  MQTT_LOG("packet dir=%s type=%u payload_len=%u rssi=%d snr=%.1f score=%d duration=%d",
           is_tx ? "tx" : "rx", packet.getPayloadType(), packet.payload_len, rssi, snr, score, duration);

  char* payload = allocScratchBuffer(1280);
  if (payload == nullptr) {
    return;
  }
  int len = buildPacketJson(payload, 1280, packet, is_tx, rssi, snr, score, duration);
  if (len <= 0 || static_cast<size_t>(len) >= 1280) {
    freeScratchBuffer(payload);
    return;
  }

  char topic[128];
  formatTopic(topic, sizeof(topic), "packets");
  for (BrokerState& broker : _brokers) {
    if (broker.spec != nullptr) {
      queuePublish(broker, topic, payload, false);
    }
  }
  freeScratchBuffer(payload);

  if (!_prefs.raw_enabled) {
    return;
  }

  char* raw_payload = allocScratchBuffer(896);
  if (raw_payload == nullptr) {
    return;
  }
  len = buildRawJson(raw_payload, 896, packet, is_tx, rssi, snr);
  if (len <= 0 || static_cast<size_t>(len) >= 896) {
    freeScratchBuffer(raw_payload);
    return;
  }

  formatTopic(topic, sizeof(topic), "raw");
  for (BrokerState& broker : _brokers) {
    if (broker.spec != nullptr) {
      queuePublish(broker, topic, raw_payload, false);
    }
  }
  freeScratchBuffer(raw_payload);
}

bool MQTTUplink::publishTelemetry(const uint8_t* lpp, uint8_t len) {
  if (!_running || lpp == nullptr || len == 0 || len > 200) {
    return false;
  }
  char* payload = allocScratchBuffer(640);
  if (payload == nullptr) {
    return false;
  }
  char ts[32];
  formatIsoTimestamp(time(nullptr), ts, sizeof(ts));
  char origin[80];
  const char* node_name = (_node_name != nullptr && _node_name[0] != 0) ? _node_name : _device_id;
  escapeJsonString(node_name, origin, sizeof(origin));
  char boot_hex[17];
  umcboot::toHex(umcboot::bootId(), boot_hex);
  int n = snprintf(payload, 640, "{\"timestamp\":\"%s\",\"origin\":\"%s\",\"boot_id\":\"%s\",\"lpp\":\"", ts, origin, boot_hex);
  static const char kHex[] = "0123456789ABCDEF";
  if (n <= 0 || n + 2 * len + 3 >= 640) {
    freeScratchBuffer(payload);
    return false;
  }
  for (uint8_t i = 0; i < len; i++) {
    payload[n++] = kHex[lpp[i] >> 4];
    payload[n++] = kHex[lpp[i] & 15];
  }
  payload[n++] = '"';
  payload[n++] = '}';
  payload[n] = 0;
  char topic[128];
  formatTopic(topic, sizeof(topic), "telemetry");
  bool queued = false;
  for (BrokerState& broker : _brokers) {
    if (broker.spec != nullptr && broker.spec->custom) {
      queued = queuePublish(broker, topic, payload, false) || queued;
    }
  }
  freeScratchBuffer(payload);
  return queued;
}

void MQTTUplink::formatStatusReply(char* reply, size_t reply_size) const {
  auto broker_state = [this](uint8_t bit) -> const char* {
    if ((_prefs.enabled_mask & bit) == 0) {
      return "off";
    }
    if (isUnsetIataValue(_prefs.iata) && !(_prefs.custom_enrol && bit == kCustomBit)) {
      return "invalid iata";
    }
    const BrokerState* broker = nullptr;
    for (const BrokerState& candidate : _brokers) {
      if (candidate.spec != nullptr && candidate.spec->bit == bit) {
        broker = &candidate;
        break;
      }
    }
    if (broker == nullptr) {
      return "retry";
    }
    if (!isBrokerConfigured(*broker)) {
      return "unconfigured";
    }
    if (broker->connected) {
      return "up";
    }
    if (_network == nullptr || !_network->isWifiConnected() || !_network->hasTimeSync()) {
      return "wait";
    }
    if (broker->client != nullptr) {
      return "conn";
    }
    if (broker->next_connect_attempt != 0 && broker->next_connect_attempt > millis()) {
      return "backoff";
    }
    return "retry";
  };

  // Only ever up to two brokers are enabled, so report the active slots instead of
  // every broker. This keeps the reply short for LoRa and is stable as brokers are added.
  auto format_slot = [this, &broker_state](const BrokerState* broker, char* buf, size_t buf_size) {
    if (broker == nullptr || broker->spec == nullptr) {
      StrHelper::strncpy(buf, "-", buf_size);
    } else if (broker->spec->custom) {
      snprintf(buf, buf_size, "custom:%s:%s", getCustomTransport(), broker_state(broker->spec->bit));
    } else {
      snprintf(buf, buf_size, "%s:%s", broker->spec->key, broker_state(broker->spec->bit));
    }
  };

  const BrokerState* primary = nullptr;
  const BrokerState* secondary = nullptr;
  for (const BrokerState& broker : _brokers) {
    if (broker.spec == nullptr || (_prefs.enabled_mask & broker.spec->bit) == 0) {
      continue;
    }
    if (primary == nullptr) {
      primary = &broker;
    } else if (secondary == nullptr) {
      secondary = &broker;
      break;
    }
  }

  char primary_slot[40];
  char secondary_slot[40];
  format_slot(primary, primary_slot, sizeof(primary_slot));
  format_slot(secondary, secondary_slot, sizeof(secondary_slot));

  snprintf(reply, reply_size,
           "> wifi:%s ntp:%s iata:%s p:%s s:%s status:%s tx:%s leaked:%lu",
           (_network != nullptr && _network->isWifiConnected()) ? "up" : "down",
           (_network != nullptr && _network->hasTimeSync()) ? "up" : "wait",
           _prefs.iata, primary_slot, secondary_slot, _prefs.status_enabled ? "on" : "off",
           _prefs.tx_enabled ? "on" : "off", static_cast<unsigned long>(_abandoned_client_count));
}

bool MQTTUplink::setEndpointEnabled(uint8_t bit, bool enabled) {
  uint8_t next_mask = _prefs.enabled_mask & kBrokerMask;
  if (enabled) {
    next_mask = normalizeEnabledMask(next_mask | bit);
    if ((next_mask & bit) == 0) {
      return false;
    }
  } else {
    for (BrokerState& broker : _brokers) {
      if (broker.spec != nullptr && broker.spec->bit == bit && broker.connected && broker.client != nullptr) {
        publishBrokerStatus(broker, false);
        break;
      }
    }
    next_mask &= ~bit;
  }
  _prefs.enabled_mask = next_mask;
  savePrefs();
  return true;
}

bool MQTTUplink::isEndpointEnabled(uint8_t bit) const {
  return (_prefs.enabled_mask & bit) != 0;
}

bool MQTTUplink::setPacketsEnabled(bool enabled) {
  _prefs.packets_enabled = enabled ? 1 : 0;
  return savePrefs();
}

bool MQTTUplink::setRawEnabled(bool enabled) {
  _prefs.raw_enabled = enabled ? 1 : 0;
  return savePrefs();
}

bool MQTTUplink::setStatusEnabled(bool enabled) {
  _prefs.status_enabled = enabled ? 1 : 0;
  return savePrefs();
}

bool MQTTUplink::setAdvertVerify(const char* value) {
  if (value == nullptr) return false;
  if (strncasecmp(value, "on", 2) == 0 && (value[2] == 0 || value[2] == ' ')) {
    _prefs.advert_verify_off = 0;
  } else if (strncasecmp(value, "off", 3) == 0 && (value[3] == 0 || value[3] == ' ')) {
    _prefs.advert_verify_off = 1;
  } else {
    return false;
  }
  return savePrefs();
}

void MQTTUplink::formatAdvertReply(char* reply, size_t reply_size) const {
  snprintf(reply, reply_size, "> verify %s, checked %lu, mqtt.advert_drop %lu (sig %lu, short %lu), advert_skip %lu, repeats %lu",
           getAdvertVerify() ? "on" : "off", (unsigned long)_advert.checked, (unsigned long)_advert.dropped(),
           (unsigned long)_advert.dropped_sig, (unsigned long)_advert.dropped_short, (unsigned long)_advert.skipped,
           (unsigned long)_advert.repeats);
}

bool MQTTUplink::setTxEnabled(bool enabled) {
  _prefs.tx_enabled = enabled ? 1 : 0;
  return savePrefs();
}

bool MQTTUplink::setIata(const char* iata) {
  if (iata == nullptr || *iata == 0) {
    return false;
  }

  char cleaned[sizeof(_prefs.iata)];
  memset(cleaned, 0, sizeof(cleaned));
  makeSafeToken(iata, cleaned, sizeof(cleaned));
  for (size_t i = 0; cleaned[i] != 0; ++i) {
    cleaned[i] = toupper(static_cast<unsigned char>(cleaned[i]));
  }
  bool changed = strcmp(cleaned, _prefs.iata) != 0;
  if (changed && !isUnsetIataValue(_prefs.iata)) {
    publishStatus(false);
  }
  if (strcmp(cleaned, MQTT_UNSET_IATA) == 0) {
    StrHelper::strncpy(_prefs.iata, MQTT_UNSET_IATA, sizeof(_prefs.iata));
    refreshIdentityStrings();
    bool saved = savePrefs();
    if (changed) {
      for (BrokerState& broker : _brokers) {
        destroyBroker(broker);
      }
    }
    return saved;
  }
  StrHelper::strncpy(_prefs.iata, cleaned, sizeof(_prefs.iata));
  refreshIdentityStrings();
  bool saved = savePrefs();
  if (changed) {
    for (BrokerState& broker : _brokers) {
      destroyBroker(broker);
    }
  }
  return saved;
}

bool MQTTUplink::setOwnerPublicKey(const char* owner_public_key) {
  if (owner_public_key == nullptr) {
    return false;
  }

  if (owner_public_key[0] == 0) {
    _prefs.owner_public_key[0] = 0;
    return savePrefs();
  }

  if (strlen(owner_public_key) != 64) {
    return false;
  }

  for (size_t i = 0; i < 64; ++i) {
    if (!isxdigit(static_cast<unsigned char>(owner_public_key[i]))) {
      return false;
    }
    _prefs.owner_public_key[i] = toupper(static_cast<unsigned char>(owner_public_key[i]));
  }
  _prefs.owner_public_key[64] = 0;
  return savePrefs();
}

bool MQTTUplink::setOwnerEmail(const char* owner_email) {
  if (owner_email == nullptr) {
    return false;
  }
  StrHelper::strncpy(_prefs.owner_email, owner_email, sizeof(_prefs.owner_email));
  return savePrefs();
}

bool MQTTUplink::setCustomHost(const char* host) {
  if (host == nullptr) {
    return false;
  }
  char cleaned[sizeof(_prefs.custom_host)];
  memset(cleaned, 0, sizeof(cleaned));
  size_t oi = 0;
  for (size_t i = 0; host[i] != 0 && oi + 1 < sizeof(cleaned); ++i) {
    unsigned char c = static_cast<unsigned char>(host[i]);
    if (c <= ' ' || c == '/' || c == ':' || c == '\\') {
      return false;
    }
    cleaned[oi++] = static_cast<char>(c);
  }
  cleaned[oi] = 0;
  bool changed = strcmp(cleaned, _prefs.custom_host) != 0;
  StrHelper::strncpy(_prefs.custom_host, cleaned, sizeof(_prefs.custom_host));
  bool saved = savePrefs();
  if (saved && changed) {
    for (BrokerState& broker : _brokers) {
      if (broker.spec != nullptr && broker.spec->bit == kCustomBit) {
        destroyBroker(broker);
      }
    }
  }
  return saved;
}

bool MQTTUplink::setCustomPort(const char* port) {
  if (port == nullptr || port[0] == 0) {
    return false;
  }
  char* end = nullptr;
  unsigned long parsed = strtoul(port, &end, 10);
  if (end == port || *end != 0 || parsed == 0 || parsed > 65535UL) {
    return false;
  }
  bool changed = _prefs.custom_port != static_cast<uint16_t>(parsed);
  _prefs.custom_port = static_cast<uint16_t>(parsed);
  bool saved = savePrefs();
  if (saved && changed) {
    for (BrokerState& broker : _brokers) {
      if (broker.spec != nullptr && broker.spec->bit == kCustomBit) {
        destroyBroker(broker);
      }
    }
  }
  return saved;
}

const char* MQTTUplink::getCustomTransport() const {
  return _prefs.custom_transport == 1 ? "wss" : "tcp";
}

bool MQTTUplink::setCustomTransport(const char* transport) {
  if (transport == nullptr) {
    return false;
  }
  uint8_t parsed;
  if (strcasecmp(transport, "tcp") == 0) {
    parsed = 0;
  } else if (strcasecmp(transport, "wss") == 0) {
#if !defined(MQTT_USE_CRT_BUNDLE)
    return false;
#endif
    parsed = 1;
  } else {
    return false;
  }
  bool changed = _prefs.custom_transport != parsed;
  _prefs.custom_transport = parsed;
  bool saved = savePrefs();
  if (saved && changed) {
    for (BrokerState& broker : _brokers) {
      if (broker.spec != nullptr && broker.spec->bit == kCustomBit) {
        destroyBroker(broker);
      }
    }
  }
  return saved;
}

// Runs on the network task: keep it short and touch nothing of the mesh. The topic is
// meshcore/<iata>/<sender id>/raw and the payload is the observer JSON, whose "data" is the packet in hex.
void MQTTUplink::onNetMessage(const char* topic, int topic_len, const char* data, int data_len, int offset,
                              int total) {
  if (topic == nullptr || data == nullptr) return;
  if (_prefs.custom_enrol && topic_len > 22 && memcmp(topic, "umcnet/v1/enrol/grant/", 22) == 0) {
    char want[100];
    const int wl = snprintf(want, sizeof(want), "umcnet/v1/enrol/grant/%s", _device_id);
    if (wl == topic_len && strncasecmp(topic, want, wl) == 0 && offset == 0 && data_len == total && data_len < (int)sizeof(_grant_in) && !_grant_ready) {
      memcpy(_grant_in, data, data_len);
      _grant_len = data_len;
      __sync_synchronize();
      _grant_ready = true;
    }
    return;
  }
  if (_prefs.custom_control && topic_len > 4 && memcmp(topic + topic_len - 4, "/cmd", 4) == 0) {
    char want[120];
    const int wl = snprintf(want, sizeof(want), "umcnet/v1/%s/dev/%s/cmd", _prefs.iata, _device_id);
    if (wl == topic_len && strncasecmp(topic, want, wl) == 0 && offset == 0 && data_len == total) {
      if (!_ctl_ready && data_len < (int)sizeof(_ctl_in)) {           // one at a time; the main loop checks and runs it
        memcpy(_ctl_in, data, data_len);
        _ctl_in_len = data_len;
        __sync_synchronize();
        _ctl_ready = true;
      } else {
        _ctl_busy++;
      }
    }
    return;
  }
  if (!_prefs.custom_bridge) return;
  if (offset != 0 || data_len != total) return;                       // a message split in pieces: skip it
  if (!umcnet::topicIsRaw(topic, topic_len)) return;
  if (umcnet::topicHasId(topic, topic_len, _device_id)) return;       // our own packet coming back
  if (umcnet::packetIsForOther(data, data_len, _device_id)) return;   // addressed to another repeater only
  uint8_t tmp[255];
  const int n = umcnet::packetFromRawJson(data, data_len, tmp, (int)sizeof(tmp));
  if (n == 0) return;
  _net_heard++;
  const uint8_t next = (uint8_t)((_net_head + 1) % kNetInbox);
  if (next == _net_tail) {                                            // the loop is behind: drop, never block
    _net_dropped++;
    return;
  }
  _net_inbox[_net_head].len = (uint8_t)n;
  memcpy(_net_inbox[_net_head].data, tmp, n);
  __sync_synchronize();
  _net_head = next;
}

// Main loop: hand queued packets to the mesh, but never more than the configured rate, so
// a busy network cannot eat this repeater's airtime.
void MQTTUplink::drainNet() {
  if (_net_tail == _net_head) return;
  const unsigned long now = millis();
  const float rate = getCustomRate();
  _net_tokens += (float)(now - _net_tokens_at) * rate / 60000.0f;
  _net_tokens_at = now;
  const float cap = rate / 4.0f < 3.0f ? 3.0f : rate / 4.0f;
  if (_net_tokens > cap) _net_tokens = cap;
  while (_net_tail != _net_head) {
    const NetPacket& pkt = _net_inbox[_net_tail];
    if (_inject_fn != nullptr && _net_tokens >= 1.0f) {
      _inject_fn(_inject_ctx, pkt.data, pkt.len);
      _net_tokens -= 1.0f;
      _net_passed++;
    } else {
      _net_dropped++;
    }
    _net_tail = (uint8_t)((_net_tail + 1) % kNetInbox);
  }
}

bool MQTTUplink::setCustomBridge(const char* value) {
  if (value == nullptr) {
    return false;
  }
  uint8_t parsed;
  if (strcasecmp(value, "on") == 0) {
    parsed = 1;
  } else if (strcasecmp(value, "off") == 0) {
    parsed = 0;
  } else {
    return false;
  }
  const bool changed = _prefs.custom_bridge != parsed;
  _prefs.custom_bridge = parsed;
  const bool saved = savePrefs();
  if (saved && changed) {                                             // reconnect so the subscription follows the setting
    for (BrokerState& broker : _brokers) {
      if (broker.spec != nullptr && broker.spec->bit == kCustomBit) {
        destroyBroker(broker);
      }
    }
  }
  return saved;
}

bool MQTTUplink::setCustomRate(const char* value) {
  if (value == nullptr) {
    return false;
  }
  const long n = strtol(value, nullptr, 10);
  if (n < 1 || n > 120) {
    return false;
  }
  _prefs.custom_rate = (uint8_t)n;
  return savePrefs();
}

void MQTTUplink::formatBridgeReply(char* reply, size_t reply_size) const {
  snprintf(reply, reply_size, "> %s, heard %lu, passed on %lu, dropped %lu, up to %u a minute",
           _prefs.custom_bridge ? "on" : "off", (unsigned long)_net_heard, (unsigned long)_net_passed,
           (unsigned long)_net_dropped, (unsigned)getCustomRate());
}

// Main loop: check one waiting command and, if it is genuine, current and allowed, run it and answer.
// A bad signature gets no answer at all (so the repeater cannot be used to test guesses), the rest do.
void MQTTUplink::drainControl() {
  const unsigned long now = millis();
  if (_ctl_after_at != 0 && (long)(now - _ctl_after_at) >= 0) {       // the answer to a reboot is out: now do it
    char cmd[40];
    strncpy(cmd, _ctl_after_cmd, sizeof(cmd));
    cmd[sizeof(cmd) - 1] = 0;
    _ctl_after_at = 0;
    char reply[200];
    reply[0] = 0;
    if (_ctl_fn != nullptr) _ctl_fn(_ctl_ctx, cmd, reply, sizeof(reply));
  }
  if (!_ctl_ready) return;
  char msg[448];
  const int len = _ctl_in_len;
  memcpy(msg, _ctl_in, len);
  msg[len] = 0;
  __sync_synchronize();
  _ctl_ready = false;
  if (!_prefs.custom_control) return;

  char id[40] = "", cmd[160] = "", sig[80] = "";
  uint64_t ts = 0, n = 0;
  if (!umcctl::jsonString(msg, len, "id", id, sizeof(id)) || !umcctl::jsonString(msg, len, "cmd", cmd, sizeof(cmd)) ||
      !umcctl::jsonString(msg, len, "sig", sig, sizeof(sig)) || !umcctl::jsonNumber(msg, len, "ts", &ts) || !umcctl::jsonNumber(msg, len, "n", &n)) {
    _ctl_bad++;
    return;
  }
  uint8_t key[32];
  if (!umcctl::keyFromHex(_prefs.control_key, key)) { _ctl_bad++; return; }
  char want[65];
  umcctl::signature(key, _device_id, ts, n, cmd, want);
  if (!umcctl::sameSignature(want, sig)) { _ctl_bad_sig++; return; }

  // genuine. Now is it current, in order, and not too many at once?
  const uint32_t clock_now = (uint32_t)time(nullptr);
  if (clock_now < 1700000000UL) { publishControlReply(id, false, "the repeater's clock is not set"); return; }
  if (_ctl_boot_epoch == 0) _ctl_boot_epoch = clock_now - (uint32_t)(millis() / 1000);
  const uint64_t drift = ts > clock_now ? ts - clock_now : clock_now - ts;
  if (drift > 300 || ts + 2 < _ctl_boot_epoch || n <= _ctl_last_n) { _ctl_old++; publishControlReply(id, false, "refused: too old, or already used"); return; }
  if (now - _ctl_window_at > 60000UL) { _ctl_window_at = now; _ctl_window_count = 0; }
  if (++_ctl_window_count > 60) { _ctl_busy++; publishControlReply(id, false, "refused: too many commands in a minute"); return; }
  _ctl_last_n = n;
  if (!umcctl::commandAllowed(cmd)) { _ctl_denied++; publishControlReply(id, false, "refused: that command cannot be run remotely"); return; }
  if (_ctl_fn == nullptr) { publishControlReply(id, false, "no command handler"); return; }
  _ctl_ok++;
  if (strcasecmp(cmd, "reboot") == 0) {                               // answer first, then restart
    snprintf(_ctl_after_cmd, sizeof(_ctl_after_cmd), "%s", cmd);
    _ctl_after_at = now + 1500;
    if (_ctl_after_at == 0) _ctl_after_at = 1;
    publishControlReply(id, true, "OK - restarting");
    return;
  }
  char reply[200];
  reply[0] = 0;
  _ctl_fn(_ctl_ctx, cmd, reply, sizeof(reply));
  publishControlReply(id, true, reply);
}

void MQTTUplink::publishControlReply(const char* id, bool ok, const char* text) {
  char esc[260];
  size_t o = 0;
  for (const char* p = text; p != nullptr && *p != 0 && o + 7 < sizeof(esc); p++) {   // quote what needs quoting
    if (*p == '"' || *p == '\\') { esc[o++] = '\\'; esc[o++] = *p; }
    else if (*p == '\n' || *p == '\r') { esc[o++] = ' '; }
    else if ((uint8_t)*p >= 0x20) { esc[o++] = *p; }
  }
  esc[o] = 0;
  char topic[120], json[420];
  snprintf(topic, sizeof(topic), "umcnet/v1/%s/dev/%s/resp", _prefs.iata, _device_id);
  snprintf(json, sizeof(json), "{\"id\":\"%s\",\"ok\":%s,\"reply\":\"%s\",\"ts\":%lu}", id, ok ? "true" : "false", esc, (unsigned long)time(nullptr));
  for (BrokerState& broker : _brokers) {
    if (broker.spec != nullptr && broker.spec->custom && broker.connected) queuePublish(broker, topic, json, false);
  }
}

bool MQTTUplink::applyJoin(const char* code, char* reply, size_t reply_size) {
  umcjoin::Join j;
  if (!umcjoin::parse(code, &j)) {
    snprintf(reply, reply_size, "Err - that is not a valid join code (copy the whole line)");
    return false;
  }
  const char* host = j.has_host ? j.host : UMCNET_DEFAULT_HOST;
  char port[8];
  snprintf(port, sizeof(port), "%u", j.has_host ? (unsigned)j.port : 443u);
  bool ok = setIata(j.iata) && setCustomHost(host) && setCustomPort(port) && setCustomTransport("wss") && setCustomUsername(j.user) &&
            setCustomPassword(j.pass) && setRawEnabled(true) && setTxEnabled(false) && setCustomRate("20") && setCustomBridge(j.bridge ? "on" : "off");
  if (ok && j.has_key) {
    char hex[65];
    umcctl::toHex(j.key, 32, hex);
    ok = setControlKey(hex) && setControl("on");
  }
  if (ok) ok = setEndpointEnabled(kCustomBit, true);
  if (!ok) {
    snprintf(reply, reply_size, "Err - could not apply it (at most two brokers can be on at once)");
    return false;
  }
  snprintf(reply, reply_size, "OK - joined %s as %s%s. It connects within a minute: get mqtt.umcnet", host, j.user, j.has_key ? ", remote control on" : "");
  return true;
}

void MQTTUplink::startKnocking() {
  _auth_refusals = 0;
  _prefs.custom_username[0] = 0;
  _prefs.custom_password[0] = 0;
  _prefs.control_key[0] = 0;                     // the approval brings a new one
  _prefs.custom_control = 0;
  _prefs.custom_enrol = 1;
  _enrol_hellos = 0;
  _enrol_next_hello = 0;
  if (_prefs.custom_host[0] == 0) setCustomHost(UMCNET_DEFAULT_HOST);
  setEndpointEnabled(kCustomBit, true);
  refreshIdentityStrings();
  savePrefs();
  MQTT_LOG("knocking again: approve this repeater on the dashboard");
  for (BrokerState& broker : _brokers) {
    if (broker.spec != nullptr && broker.spec->bit == kCustomBit) destroyBroker(broker);
  }
}

bool MQTTUplink::setUmcNet(const char* value) {
  if (value == nullptr) return false;
  if (strcasecmp(value, "off") == 0) {
    _prefs.custom_enrol = 0;
    savePrefs();
    return setEndpointEnabled(kCustomBit, false);
  }
  if (strcasecmp(value, "rejoin") == 0) {                                       // forget this account and ask to join again
    startKnocking();
    return true;
  }
  if (strcasecmp(value, "on") != 0) return false;
  if (_prefs.custom_username[0] != 0 && _prefs.custom_host[0] != 0) {            // already joined: just switch the link on
    _prefs.custom_enrol = 0;
    savePrefs();
    return setEndpointEnabled(kCustomBit, true);
  }
  // No account yet: fill in everything this network needs and ask the dashboard to let us join.
  _prefs.custom_enrol = 1;
  _enrol_hellos = 0;
  if (_prefs.custom_host[0] == 0) setCustomHost(UMCNET_DEFAULT_HOST);
  setCustomPort("443");
  setCustomTransport("wss");
  const bool ok = setEndpointEnabled(kCustomBit, true);
  refreshIdentityStrings();
  savePrefs();
  for (BrokerState& broker : _brokers) {
    if (broker.spec != nullptr && broker.spec->bit == kCustomBit) destroyBroker(broker);   // reconnect as the enrol account
  }
  return ok;
}

// Every minute for the first five minutes, then every five minutes, until the dashboard answers.
void MQTTUplink::enrolTick() {
  if (!_running || !isEnrolling()) return;
  const unsigned long now = millis();
  if (now < _enrol_next_hello) return;
  for (BrokerState& broker : _brokers) {
    if (broker.spec == nullptr || broker.spec->bit != kCustomBit || !broker.connected || broker.client == nullptr) continue;
    if (_network == nullptr || !_network->hasTimeSync()) return;                   // the request is signed with the time
    sendEnrolHello(broker);
    _enrol_hellos = _enrol_hellos < 250 ? _enrol_hellos + 1 : _enrol_hellos;
    _enrol_next_hello = now + (_enrol_hellos < 5 ? 60000UL : 300000UL);
    return;
  }
}

void MQTTUplink::sendEnrolHello(BrokerState& broker) {
  uint8_t rnd[8];
  for (int i = 0; i < 8; i += 4) {
    const uint32_t r = esp_random();
    memcpy(&rnd[i], &r, 4);
  }
  char nonce[17];
  umcctl::toHex(rnd, 8, nonce);
  for (char* c = nonce; *c; c++) if (*c >= 'A' && *c <= 'F') *c = (char)(*c - 'A' + 'a');
  const uint32_t ts = (uint32_t)time(nullptr);
  char msg[160];
  const size_t ml = umcenrol::helloMessage(_device_id, ts, nonce, msg, sizeof(msg));
  if (ml == 0) return;
  uint8_t sig[64];
  _identity->sign(sig, reinterpret_cast<const uint8_t*>(msg), (int)ml);
  char sig_hex[129];
  umcctl::toHex(sig, 64, sig_hex);
  const char* name = (_node_name != nullptr && _node_name[0] != 0) ? _node_name : _device_id;
  char body[420];
  const char* fw =
#ifdef UMC_VERSION
      UMC_VERSION;
#else
      FIRMWARE_VERSION;
#endif
  if (umcenrol::helloJson(_device_id, name, fw, board.getManufacturerName(), ts, nonce, sig_hex, body, sizeof(body)) == 0) return;
  MQTT_LOG("knocking: asking to join (attempt %u)", (unsigned)_enrol_hellos + 1);
  queuePublish(broker, umcenrol::kTopicHello, body, false);
}

// The dashboard approved us: open the grant (only this repeater's key can), apply it exactly like a join code.
void MQTTUplink::drainGrant() {
  if (!_grant_ready) return;
  char text[sizeof(_grant_in)];
  const int n = _grant_len;
  memcpy(text, _grant_in, n);
  text[n] = 0;
  __sync_synchronize();
  _grant_ready = false;
  umcenrol::Grant g;
  if (!umcenrol::parseGrant(text, &g)) {
    MQTT_LOG("grant: not understood");
    return;
  }
  uint8_t shared[32];
  _identity->calcSharedSecret(shared, g.eph);
  char code[200];
  if (!umcenrol::openGrant(g, shared, _identity->pub_key, code, sizeof(code))) {
    MQTT_LOG("grant: not for this repeater, or damaged");
    return;
  }
  char reply[160];
  _prefs.custom_enrol = 0;                       // so the new account, not the doorbell, is used from here on
  if (applyJoin(code, reply, sizeof(reply))) {
    MQTT_LOG("grant applied: %s", reply);
  } else {
    _prefs.custom_enrol = 1;
    MQTT_LOG("grant could not be applied: %s", reply);
  }
  savePrefs();
}

void MQTTUplink::formatUmcNetReply(char* reply, size_t reply_size) const {
  const bool on = (_prefs.enabled_mask & kCustomBit) != 0;
  char status[160], state[40] = "off";
  formatStatusReply(status, sizeof(status));                         // "... p:custom:wss:up s:- ..."
  const char* c = strstr(status, "custom:");
  if (on && c != nullptr) {
    size_t i = 0;
    while (c[i] != 0 && c[i] != ' ' && i + 1 < sizeof(state)) { state[i] = c[i]; i++; }
    state[i] = 0;
  }
  if (_prefs.custom_enrol && _prefs.custom_username[0] == 0) {
    snprintf(reply, reply_size, "> %s, asking to join: approve %.8s on the dashboard, broker %s", on ? "on" : "off", _device_id, state);
    return;
  }
  if (_prefs.custom_username[0] == 0) {
    snprintf(reply, reply_size, "> off, not joined yet: set mqtt.umcnet on (or set mqtt.join <code>)");
    return;
  }
  snprintf(reply, reply_size, "> %s, joined as %s, area %s, broker %s, bridge %s, control %s", on ? "on" : "off", _prefs.custom_username, _prefs.iata, state,
           _prefs.custom_bridge ? "on" : "off", _prefs.custom_control ? "on" : "off");
}

bool MQTTUplink::setControl(const char* value) {
  if (value == nullptr) return false;
  uint8_t parsed;
  if (strcasecmp(value, "on") == 0) parsed = 1;
  else if (strcasecmp(value, "off") == 0) parsed = 0;
  else return false;
  if (parsed && _prefs.control_key[0] == 0) return false;            // never listen without a key
  const bool changed = _prefs.custom_control != parsed;
  _prefs.custom_control = parsed;
  const bool saved = savePrefs();
  if (saved && changed) {
    for (BrokerState& broker : _brokers) {
      if (broker.spec != nullptr && broker.spec->custom) destroyBroker(broker);   // reconnect so the subscription follows
    }
  }
  return saved;
}

bool MQTTUplink::setControlKey(const char* hex64) {
  uint8_t k[32];
  if (!umcctl::keyFromHex(hex64, k)) return false;
  StrHelper::strncpy(_prefs.control_key, hex64, sizeof(_prefs.control_key));
  _ctl_last_n = 0;
  return savePrefs();
}

void MQTTUplink::formatControlReply(char* reply, size_t reply_size) const {
  snprintf(reply, reply_size, "> %s, key %s, obeyed %lu, refused %lu (bad signature %lu, old %lu, not allowed %lu, malformed %lu)",
           _prefs.custom_control ? "on" : "off", _prefs.control_key[0] ? "set" : "not set", (unsigned long)_ctl_ok,
           (unsigned long)(_ctl_bad_sig + _ctl_old + _ctl_denied + _ctl_bad + _ctl_busy), (unsigned long)_ctl_bad_sig,
           (unsigned long)_ctl_old, (unsigned long)_ctl_denied, (unsigned long)_ctl_bad);
}

bool MQTTUplink::setCustomUsername(const char* username) {
  if (username == nullptr) {
    return false;
  }
  StrHelper::strncpy(_prefs.custom_username, username, sizeof(_prefs.custom_username));
  refreshIdentityStrings();
  bool saved = savePrefs();
  if (saved) {
    for (BrokerState& broker : _brokers) {
      if (broker.spec != nullptr && broker.spec->bit == kCustomBit) {
        destroyBroker(broker);
      }
    }
  }
  return saved;
}

bool MQTTUplink::setCustomPassword(const char* password) {
  if (password == nullptr) {
    return false;
  }
  StrHelper::strncpy(_prefs.custom_password, password, sizeof(_prefs.custom_password));
  bool saved = savePrefs();
  if (saved) {
    for (BrokerState& broker : _brokers) {
      if (broker.spec != nullptr && broker.spec->bit == kCustomBit) {
        destroyBroker(broker);
      }
    }
  }
  return saved;
}

bool MQTTUplink::isAnyBrokerConnected() const {
  for (const BrokerState& broker : _brokers) {
    if (broker.spec != nullptr && broker.connected) {
      return true;
    }
  }
  return false;
}

const char* MQTTUplink::getAggregateBrokerState() const {
  uint8_t enabled_count = 0;
  uint8_t connected_count = 0;

  for (const BrokerState& broker : _brokers) {
    if (broker.spec == nullptr || (broker.spec->bit & _prefs.enabled_mask) == 0) {
      continue;
    }
    enabled_count++;
    if (broker.connected) {
      connected_count++;
    }
  }

  if (enabled_count == 0 || connected_count == 0) {
    return "down";
  }
  if (connected_count < enabled_count) {
    return "degraded";
  }
  return "up";
}

#else

MQTTUplink::MQTTUplink(mesh::RTCClock&, mesh::LocalIdentity&)
    : _fs(nullptr), _rtc(nullptr), _identity(nullptr), _running(false), _last_status_publish(0),
      _token_refresh_count(0), _abandoned_client_count(0), _token_refresh_active_until_ms(0), _last_status{}, _node_name(nullptr), _network(nullptr) {
  MQTTPrefsStore::setDefaults(_prefs);
}

bool MQTTUplink::savePrefs() { return false; }
void MQTTUplink::begin(FILESYSTEM*) {}
void MQTTUplink::end() {}
void MQTTUplink::loop(const MQTTStatusSnapshot&) {}
void MQTTUplink::publishPacket(const mesh::Packet&, bool, int, float, int, int) {}
bool MQTTUplink::publishTelemetry(const uint8_t*, uint8_t) { return false; }
void MQTTUplink::formatStatusReply(char* reply, size_t reply_size) const { snprintf(reply, reply_size, "> unsupported"); }
bool MQTTUplink::setEndpointEnabled(uint8_t, bool) { return false; }
bool MQTTUplink::isEndpointEnabled(uint8_t) const { return false; }
bool MQTTUplink::setPacketsEnabled(bool) { return false; }
bool MQTTUplink::setRawEnabled(bool) { return false; }
bool MQTTUplink::setStatusEnabled(bool) { return false; }
bool MQTTUplink::setTxEnabled(bool) { return false; }
bool MQTTUplink::setAdvertVerify(const char*) { return false; }
void MQTTUplink::formatAdvertReply(char* reply, size_t n) const { snprintf(reply, n, "> unsupported"); }
bool MQTTUplink::setIata(const char*) { return false; }
bool MQTTUplink::isActive() const { return false; }
bool MQTTUplink::setOwnerPublicKey(const char*) { return false; }
bool MQTTUplink::setOwnerEmail(const char*) { return false; }
bool MQTTUplink::setCustomHost(const char*) { return false; }
bool MQTTUplink::setCustomPort(const char*) { return false; }
bool MQTTUplink::setCustomUsername(const char*) { return false; }
bool MQTTUplink::setCustomBridge(const char*) { return false; }
bool MQTTUplink::setCustomRate(const char*) { return false; }
bool MQTTUplink::setControl(const char*) { return false; }
bool MQTTUplink::applyJoin(const char*, char* reply, size_t n) { snprintf(reply, n, "Err - unsupported"); return false; }
bool MQTTUplink::setUmcNet(const char*) { return false; }
void MQTTUplink::startKnocking() {}
void MQTTUplink::pauseForUpdate(bool) {}
bool MQTTUplink::isEnrolling() const { return false; }
void MQTTUplink::formatUmcNetReply(char* reply, size_t n) const { snprintf(reply, n, "> unsupported"); }
bool MQTTUplink::setControlKey(const char*) { return false; }
void MQTTUplink::formatControlReply(char* reply, size_t reply_size) const { snprintf(reply, reply_size, "> unsupported"); }
void MQTTUplink::formatBridgeReply(char* reply, size_t reply_size) const { snprintf(reply, reply_size, "> unsupported"); }
bool MQTTUplink::setCustomPassword(const char*) { return false; }
bool MQTTUplink::sendStatusNow() { return false; }
bool MQTTUplink::isAnyBrokerConnected() const { return false; }
const char* MQTTUplink::getAggregateBrokerState() const { return "down"; }
bool MQTTUplink::isTokenRefreshInProgress() const { return false; }

#endif

#endif
