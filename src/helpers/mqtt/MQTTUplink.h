#pragma once

#ifdef WITH_MQTT_UPLINK

#include <Mesh.h>
#include <helpers/NetworkStateProvider.h>
#include <target.h>

#include "JWTHelper.h"
#include "MQTTPrefs.h"
#include <helpers/umc/UmcAdvertVerify.h>

#if defined(ESP_PLATFORM)
#include <mqtt_client.h>
#endif

struct MQTTStatusSnapshot {
  int battery_mv;
  uint32_t uptime_secs;
  uint16_t error_flags;
  uint16_t queue_len;
  int noise_floor;
  uint32_t tx_air_secs;
  uint32_t rx_air_secs;
  uint32_t recv_errors;
  uint32_t packets_sent;
  uint32_t packets_received;
  float radio_freq;
  float radio_bw;
  uint8_t radio_sf;
  uint8_t radio_cr;
  bool repeat_enabled;
};

class MQTTUplink {
public:
  explicit MQTTUplink(mesh::RTCClock& rtc, mesh::LocalIdentity& identity);

  void begin(FILESYSTEM* fs);
  void end();
  void loop(const MQTTStatusSnapshot& snapshot);
  void publishPacket(const mesh::Packet& packet, bool is_tx, int rssi, float snr, int score = -1,
                     int duration = -1);

  // UMC: the repeater's own sensor readings (Cayenne LPP, hex) to the UMC Net broker only, never to public brokers.
  bool publishTelemetry(const uint8_t* lpp, uint8_t len);   // true if queued to at least one broker

  bool isRunning() const { return _running; }
  bool isActive() const;

  void formatStatusReply(char* reply, size_t reply_size) const;

  bool setEndpointEnabled(uint8_t bit, bool enabled);
  bool isEndpointEnabled(uint8_t bit) const;
  bool setPacketsEnabled(bool enabled);
  bool isPacketsEnabled() const { return _prefs.packets_enabled != 0; }
  bool setRawEnabled(bool enabled);
  bool isRawEnabled() const { return _prefs.raw_enabled != 0; }
  bool setStatusEnabled(bool enabled);
  bool isStatusEnabled() const { return _prefs.status_enabled != 0; }
  bool setTxEnabled(bool enabled);
  bool isTxEnabled() const { return _prefs.tx_enabled != 0; }
  bool setIata(const char* iata);
  const char* getIata() const { return _prefs.iata; }
  const char* getClientVersion() const;
  const char* getClientEnv() const;
  void setNodeNameSource(const char* node_name) { _node_name = node_name; }
  bool setOwnerPublicKey(const char* owner_public_key);
  const char* getOwnerPublicKey() const { return _prefs.owner_public_key; }
  bool setOwnerEmail(const char* owner_email);
  const char* getOwnerEmail() const { return _prefs.owner_email; }
  bool setCustomHost(const char* host);
  const char* getCustomHost() const { return _prefs.custom_host; }
  bool setCustomPort(const char* port);
  uint16_t getCustomPort() const { return _prefs.custom_port; }
  bool setCustomTransport(const char* transport);
  const char* getCustomTransport() const;
  bool setCustomUsername(const char* username);
  const char* getCustomUsername() const { return _prefs.custom_username; }
  bool setCustomPassword(const char* password);

  // UMC Net: with `mqtt.custom.bridge on`, the uplink also listens on the custom broker for the
  // raw packets other repeaters publish, and hands each one to this callback (from the main
  // loop, not the network task), at no more than `mqtt.custom.rate` a minute.
  typedef void (*InjectFn)(void* ctx, const uint8_t* raw, size_t len);
  void setInjectCallback(InjectFn fn, void* ctx) { _inject_fn = fn; _inject_ctx = ctx; }
  bool setCustomBridge(const char* value);   // on | off
  bool getCustomBridge() const { return _prefs.custom_bridge != 0; }
  bool setCustomRate(const char* value);     // packets a minute, 1..120
  uint8_t getCustomRate() const { return _prefs.custom_rate ? _prefs.custom_rate : 20; }
  void formatBridgeReply(char* reply, size_t reply_size) const;

  // UMC Net remote control: signed commands arrive on umcnet/v1/<area>/dev/<device id>/cmd and the
  // answer goes to .../resp. Off by default; needs a 64-hex key shared with whoever operates it.
  // The commands are checked and run from the main loop (never the network task).
  typedef void (*ControlFn)(void* ctx, const char* cmd, char* reply, size_t reply_size);
  void setControlCallback(ControlFn fn, void* ctx) { _ctl_fn = fn; _ctl_ctx = ctx; }
  bool setControl(const char* value);        // on | off
  bool setControlKey(const char* hex64);
  bool getControl() const { return _prefs.custom_control != 0; }
  bool hasControlKey() const { return _prefs.control_key[0] != 0; }
  void formatControlReply(char* reply, size_t reply_size) const;

  // Join UMC Net with one line: `set mqtt.join <code>` applies the account, the area, the broker (the
  // defaults baked into this firmware unless the code names another), raw packets on, transmitted off,
  // the bridge as the code says, and the control key if it has one. `set mqtt.umcnet on|off` is the switch.
  bool applyJoin(const char* code, char* reply, size_t reply_size);
  bool setUmcNet(const char* value);         // on | off: with no account yet, on asks the dashboard to let this repeater join
  bool isEnrolling() const;
  void pauseForUpdate(bool pause);           // close the broker connections while a firmware download runs (it needs the memory); resumes by itself
  void formatUmcNetReply(char* reply, size_t reply_size) const;
  // Adverts heard on the radio are checked (structure and signature) before they go to a broker; bad ones
  // are dropped and counted. `set mqtt.advert.verify on|off`, default on.
  bool setAdvertVerify(const char* value);   // on | off
  bool getAdvertVerify() const { return _prefs.advert_verify_off == 0; }
  uint32_t getAdvertDrop() const { return _advert.dropped(); }   // mqtt.advert_drop
  uint32_t getAdvertSkip() const { return _advert.skipped; }     // advert_skip
  void formatAdvertReply(char* reply, size_t reply_size) const;
  bool hasCustomPassword() const { return _prefs.custom_password[0] != 0; }
  bool sendStatusNow();
  bool isAnyBrokerConnected() const;
  const char* getAggregateBrokerState() const;
  void setNetworkStateProvider(NetworkStateProvider* network) { _network = network; }
  uint32_t getTokenRefreshCount() const { return _token_refresh_count; }
  uint32_t getAbandonedClientCount() const { return _abandoned_client_count; }
  bool isTokenRefreshInProgress() const;

private:
#if defined(ESP_PLATFORM)
  struct BrokerSpec {
    const char* key;
    const char* label;
    const char* host;
    const char* uri;
    uint8_t bit;
    bool custom;
    // Per-broker JWT lifetime in seconds; 0 = use the default kTokenLifetimeSecs. waev enforces a
    // shorter max token lifetime than the curated default, so it gets its own (matches its config).
    uint32_t token_ttl_secs;
  };

  struct BrokerState {
    const BrokerSpec* spec;
    esp_mqtt_client_handle_t client;
    bool connected;
    bool started;
    bool connect_announced;
    bool reconnect_pending;
    unsigned long last_connect_attempt;
    unsigned long next_connect_attempt;
    unsigned long connected_since_ms;
    time_t token_expires_at;
    uint8_t reconnect_failures;
    char username[70];
    char* token;
    char client_id[48];
    char uri[144];
    char status_topic[128];
    char offline_payload[512];
  };
#endif

  FILESYSTEM* _fs;
  mesh::RTCClock* _rtc;
  mesh::LocalIdentity* _identity;
  MQTTPrefs _prefs;
  bool _running;
  unsigned long _last_status_publish;
  uint32_t _token_refresh_count;
  // Clients never freed because heap_caps_check_integrity_all() failed at teardown.
  // Each one leaks its TLS context and task stack (~45KB of internal RAM).
  uint32_t _abandoned_client_count;
  unsigned long _token_refresh_active_until_ms;
  MQTTStatusSnapshot _last_status;
  umcadv::Counters _advert;
  umcadv::Budget _advert_budget;
  umcadv::VerdictCache _advert_cache;
  char _device_id[65];
  const char* _node_name;

  // packets heard from the broker, waiting for the main loop (the network task writes, the loop reads)
  struct NetPacket {
    uint8_t len;
    uint8_t data[255];
  };
  static constexpr uint8_t kNetInbox = 8;
  NetPacket _net_inbox[kNetInbox];
  volatile uint8_t _net_head = 0, _net_tail = 0;
  InjectFn _inject_fn = nullptr;
  void* _inject_ctx = nullptr;
  uint32_t _net_heard = 0, _net_passed = 0, _net_dropped = 0;
  float _net_tokens = 0;
  unsigned long _net_tokens_at = 0;
  char _ctl_in[448];
  volatile int _ctl_in_len = 0;
  volatile bool _ctl_ready = false;
  ControlFn _ctl_fn = nullptr;
  void* _ctl_ctx = nullptr;
  uint32_t _ctl_ok = 0, _ctl_bad_sig = 0, _ctl_old = 0, _ctl_denied = 0, _ctl_busy = 0, _ctl_bad = 0;
  uint64_t _ctl_last_n = 0;
  unsigned long _ctl_window_at = 0;
  uint8_t _ctl_window_count = 0;
  unsigned long _ctl_after_at = 0;                // a command that must wait until its answer has been sent (reboot)
  char _ctl_after_cmd[40] = {0};
  uint32_t _ctl_boot_epoch = 0;
  void drainControl();
  // zero-touch enrolment (docs/umc/ENROL.md)
  volatile bool _ota_pause = false;
  volatile unsigned long _ota_pause_since = 0;
  unsigned long _enrol_next_hello = 0;
  uint8_t _enrol_hellos = 0;
  volatile uint8_t _auth_refusals = 0;             // the broker refused our account: after a few, knock again
  volatile bool _rejoin_wanted = false;
  char _grant_in[400];
  volatile int _grant_len = 0;
  volatile bool _grant_ready = false;
  void enrolTick();
  void startKnocking();                            // forget the saved account and ask to join again
  void sendEnrolHello(BrokerState& broker);
  void drainGrant();
  const char* customPassword() const;
  void publishControlReply(const char* id, bool ok, const char* text);
  static MQTTUplink* _self;
  void onNetMessage(const char* topic, int topic_len, const char* data, int data_len, int offset, int total);
  void drainNet();
  NetworkStateProvider* _network;

#if defined(ESP_PLATFORM)
  static constexpr uint8_t kEastmeshBit = 0x01;
  static constexpr uint8_t kLetsmeshEuBit = 0x02;
  static constexpr uint8_t kLetsmeshUsBit = 0x04;
  static constexpr uint8_t kCustomBit = 0x08;
  static constexpr uint8_t kMeshmapperBit = 0x10;
  static constexpr uint8_t kWaevBit = 0x20;
  static constexpr uint8_t kBrokerMask = 0x3F;
  static constexpr uint8_t kMaxEnabledBrokers = 2;
  static constexpr size_t kBrokerCount = 6;
  static const BrokerSpec kBrokerSpecs[kBrokerCount];
  static bool isUnsetIataValue(const char* iata);
  static const char* brokerCaCert(const BrokerSpec& spec);

  BrokerState _brokers[kBrokerCount];

  static void handleMqttEvent(void* handler_args, esp_event_base_t base, int32_t event_id, void* event_data);
  static void scheduleBrokerRetry(BrokerState& broker, unsigned long now_ms, bool count_failure);
  bool hasEnabledBroker() const;
  uint8_t countEnabledBrokers() const;
  uint8_t countConnectedBrokers() const;
  static uint8_t normalizeEnabledMask(uint8_t mask);
  bool hasConnectHeadroom(const BrokerState& broker) const;
  bool preflightBroker(BrokerState& broker) const;
  const char* brokerHost(const BrokerState& broker) const;
  uint16_t brokerPort(const BrokerState& broker) const;
  bool brokerUsesWss(const BrokerState& broker) const;
  const char* brokerUri(BrokerState& broker) const;
  bool isBrokerConfigured(const BrokerState& broker) const;
  void formatTopic(char* dst, size_t dst_size, const char* leaf) const;
  void refreshIdentityStrings();
  void refreshBrokerIdentity(BrokerState& broker);
  void refreshBrokerState(BrokerState& broker);
  void ensureBroker(BrokerState& broker, bool allow_new_connect);
  void destroyBroker(BrokerState& broker, bool reset_retry_state = true);
  bool refreshToken(BrokerState& broker);
  void publishStatus(bool online);
  void publishBrokerStatus(BrokerState& broker, bool online);
  bool queuePublish(BrokerState& broker, const char* topic, const char* payload, bool retain);
  int buildStatusJson(char* buffer, size_t buffer_size, bool online, bool custom) const;   // custom: adds boot_id and the advert counters
  int buildPacketJson(char* buffer, size_t buffer_size, const mesh::Packet& packet, bool is_tx, int rssi, float snr,
                      int score, int duration) const;
  int buildRawJson(char* buffer, size_t buffer_size, const mesh::Packet& packet, bool is_tx, int rssi, float snr) const;
  static void escapeJsonString(const char* input, char* output, size_t output_size);
  static void makeSafeToken(const char* input, char* output, size_t output_size);
  static void bytesToHexUpper(const uint8_t* src, size_t len, char* dst, size_t dst_size);
  static void formatIsoTimestamp(time_t ts, char* dst, size_t dst_size);
#endif

  bool savePrefs();
};

#endif
