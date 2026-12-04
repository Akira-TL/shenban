#pragma once

#include <stdbool.h>

#include "protocol.h"

enum {
    ATOM_SSID_MAX = 32,
    ATOM_WIFI_PASSWORD_MAX = 64,
};

typedef struct {
    char ssid[ATOM_SSID_MAX + 1];
    char password[ATOM_WIFI_PASSWORD_MAX + 1];
    char device_key[ATOM_DEVICE_KEY_MAX + 1];
} atom_credentials_t;

bool atom_credentials_load(atom_credentials_t *credentials);
bool atom_button_pressed(void);
bool atom_setup_button(void);
bool atom_provision(void);
