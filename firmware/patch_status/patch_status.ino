#include <LiquidCrystal.h>
#include <string.h>

// Preserve the proven RS, E, D4, D5, D6, D7 wiring.
LiquidCrystal lcd(12, 11, 5, 4, 3, 2);

const unsigned long LINK_TIMEOUT_MS = 8000;
char input[32];
byte used = 0;
byte inputError = 0;  // 1 = invalid ASCII/framing, 2 = overlong command
bool sawCR = false;
bool hostActive = false;
unsigned long lastContact = 0;

void displayStatus(const char *text) {
  lcd.setCursor(0, 0);
  lcd.print(F("PATCH           "));
  lcd.setCursor(0, 1);
  lcd.print(F("                "));
  lcd.setCursor(0, 1);
  lcd.print(text);  // Only fixed, validated labels of at most 10 characters.
}

void handleCommand() {
  input[used] = '\0';
  if (strcmp(input, "HELLO 1") == 0) {
    hostActive = true;
    lastContact = millis();
    Serial.println(F("PATCH 1 READY"));
    return;
  }
  if (strncmp(input, "HELLO ", 6) == 0) {
    Serial.println(F("ERR VERSION"));
    return;
  }

  const char *label = NULL;
  if (strcmp(input, "STATE READY") == 0) label = "Ready";
  else if (strcmp(input, "STATE THINKING") == 0) label = "Thinking";
  else if (strcmp(input, "STATE RESPONDING") == 0) label = "Responding";
  else if (strcmp(input, "STATE ERROR") == 0) label = "Error";
  else if (strcmp(input, "STATE OFFLINE") == 0) label = "Offline";

  if (label == NULL) {
    Serial.println(F("ERR COMMAND"));
    return;
  }
  // STATE also works independently in the IDE Serial Monitor.
  hostActive = true;
  lastContact = millis();
  displayStatus(label);
  Serial.print(F("OK "));
  Serial.println(input + 6);
}

void setup() {
  lcd.begin(16, 2);
  displayStatus("Offline");
  Serial.begin(9600);
  Serial.println(F("PATCH 1 BOOT"));
}

void loop() {
  while (Serial.available() > 0) {
    const int value = Serial.read();
    if (value < 0) break;
    if (value == '\n') {
      if (inputError == 2) Serial.println(F("ERR OVERFLOW"));
      else if (inputError != 0) Serial.println(F("ERR COMMAND"));
      else handleCommand();
      used = 0;
      inputError = 0;
      sawCR = false;
    } else if (inputError == 0) {
      if (value == '\r' && !sawCR) {
        sawCR = true;  // Accept CRLF, but never an embedded CR.
      } else if (sawCR || value < 32 || value > 126) {
        inputError = 1;
      } else if (used >= sizeof(input) - 1) {
        inputError = 2;
      } else {
        input[used++] = static_cast<char>(value);
      }
    }
  }

  // An externally powered LCD must not retain a stale status after a host crash.
  if (hostActive && millis() - lastContact >= LINK_TIMEOUT_MS) {
    hostActive = false;
    displayStatus("Offline");
    Serial.println(F("PATCH 1 LOST"));
  }
}
