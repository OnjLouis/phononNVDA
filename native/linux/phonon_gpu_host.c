/* SPDX-License-Identifier: GPL-2.0-or-later
 *
 * Phonon's Vulkan engine in a process of its own, for LINDA on Linux.
 *
 * A graphics driver is a host library with host dependencies. LINDA may run on another
 * distribution's Python and C library, as its Nix package does, where none of them load. This
 * program is started with the host's own dynamic loader, and a driver fault ends only it.
 *
 * It speaks to addon/synthDrivers/phononLocal/_linux_gpu.py over stdin and stdout. Every message is
 * a kind byte, a little-endian 32-bit length and that many bytes. After each AUDIO message it reads
 * one byte: 1 to go on, 0 to stop. It exits when stdin closes. x86-64 and aarch64 Linux, both little-endian.
 */
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "ptts.h"

enum { OPEN = 1, VOICE, LANGUAGE, TEMPERATURE, ADD_VOICE, SPEAK, ADAPTERS };
enum { OK = 1, ERROR, AUDIO, COMPLETE };

#define ID_BYTES 16
#define MAX_BODY (1024 * 1024)
#define MAX_ERROR 512

static int out = -1;
static PttsHandle *engine;

static void read_all(void *data, size_t count)
{
	char *at = data;
	while (count) {
		ssize_t n = read(STDIN_FILENO, at, count);
		if (n < 0 && errno == EINTR)
			continue;
		if (n <= 0)
			_exit(0); /* The add-on has closed the engine, or has gone. */
		at += n;
		count -= (size_t)n;
	}
}

static void write_all(const void *data, size_t count)
{
	const char *at = data;
	while (count) {
		ssize_t n = write(out, at, count);
		if (n < 0 && errno == EINTR)
			continue;
		if (n <= 0)
			_exit(0);
		at += n;
		count -= (size_t)n;
	}
}

static void send_message(uint8_t kind, const void *body, size_t length)
{
	uint8_t header[5] = { kind };
	uint32_t size = (uint32_t)length;
	memcpy(header + 1, &size, sizeof(size));
	write_all(header, sizeof(header));
	write_all(body, length);
}

static void send_error(const PttsHandle *h)
{
	const char *error = ptts_last_error(h);
	if (!error)
		error = "Unknown native engine error";
	send_message(ERROR, error, strnlen(error, MAX_ERROR));
}

static void send_status(bool success)
{
	if (success)
		send_message(OK, "", 0);
	else
		send_error(engine);
}

static bool on_audio(const float *pcm, size_t n, void *user)
{
	uint8_t more = 0;
	(void)user;
	send_message(AUDIO, pcm, n * sizeof(*pcm));
	read_all(&more, 1);
	return more == 1;
}

/* Each adapter is its own message: the 16-byte UUID, then the name. */
static void on_adapter(const uint8_t *id, const char *name, void *user)
{
	uint8_t body[ID_BYTES + 256];
	size_t length = strnlen(name, sizeof(body) - ID_BYTES);
	(void)user;
	memcpy(body, id, ID_BYTES);
	memcpy(body + ID_BYTES, name, length);
	send_message(AUDIO, body, ID_BYTES + length);
}

static void open_engine(const char *body, uint32_t length)
{
	static const uint8_t automatic[ID_BYTES];
	const char *model = body + ID_BYTES;
	const char *end = length > ID_BYTES ? memchr(model, 0, length - ID_BYTES) : NULL;
	const char *name;
	if (engine || !end)
		_exit(2);
	/* The body has a NUL after its last byte, so the language ends there. */
	engine = ptts_new_vulkan(model, end + 1,
		memcmp(body, automatic, ID_BYTES) ? (const uint8_t *)body : NULL);
	if (!engine) {
		send_error(NULL);
		return;
	}
	name = ptts_vulkan_name(engine);
	send_message(OK, name ? name : "", name ? strlen(name) : 0);
}

static void speak(const char *text)
{
	PttsResult result = { 0 };
	struct __attribute__((packed)) {
		uint32_t frames;
		uint64_t samples;
		double ttfa_ms, total_ms;
	} reply;
	if (!ptts_speak(engine, text, on_audio, NULL, &result)) {
		send_error(engine);
		return;
	}
	reply.frames = result.frames;
	reply.samples = result.samples;
	reply.ttfa_ms = result.ttfa_ms;
	reply.total_ms = result.total_ms;
	send_message(COMPLETE, &reply, sizeof(reply));
}

int main(void)
{
	int null = open("/dev/null", O_RDWR | O_CLOEXEC);
	/* A driver that prints must not write into the messages. */
	out = fcntl(STDOUT_FILENO, F_DUPFD_CLOEXEC, 3);
	if (out < 0 || null < 0 || dup2(null, STDOUT_FILENO) < 0)
		return 1;
	for (;;) {
		uint8_t header[5];
		uint32_t length;
		char *body;
		read_all(header, sizeof(header));
		memcpy(&length, header + 1, sizeof(length));
		if (length > MAX_BODY || !(body = malloc((size_t)length + 1)))
			return 2;
		read_all(body, length);
		body[length] = 0;
		if (!engine && header[0] != OPEN && header[0] != ADAPTERS)
			return 2;
		switch (header[0]) {
		case OPEN:
			open_engine(body, length);
			break;
		case VOICE:
			send_status(ptts_set_voice(engine, body));
			break;
		case LANGUAGE:
			send_status(ptts_set_language(engine, body));
			break;
		case TEMPERATURE: {
			float value;
			if (length != sizeof(value))
				return 2;
			memcpy(&value, body, sizeof(value));
			send_status(ptts_set_temperature(engine, value));
			break;
		}
		case ADD_VOICE: { /* The name, a NUL and the path of its file. */
			const char *end = memchr(body, 0, length);
			if (!end)
				return 2;
			send_status(ptts_add_voice(engine, body, end + 1));
			break;
		}
		case SPEAK:
			speak(body);
			break;
		case ADAPTERS:
			if (ptts_vulkan_adapters(on_adapter, NULL))
				send_message(OK, "", 0);
			else
				send_error(NULL);
			break;
		default:
			return 2;
		}
		free(body);
	}
}
