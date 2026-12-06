package main

import (
	"bytes"
	"encoding/json"
	"io"
	"math"
	"slices"
	"time"
	"unicode/utf8"
)

// The schema has required nullable fields. A missing field is different from null.
type bridgeFields map[string]any

// Schema 3 uses exact field names and rejects duplicate keys at every depth.
func decodeBridgeObject(raw []byte) bridgeFields {
	if !utf8.Valid(raw) {
		return nil
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.UseNumber()
	value, ok := readBridgeValue(dec, 0)
	if !ok {
		return nil
	}
	if _, err := dec.Token(); err != io.EOF {
		return nil
	}
	object, _ := value.(bridgeFields)
	return object
}

func readBridgeValue(dec *json.Decoder, depth int) (any, bool) {
	if depth > 64 {
		return nil, false
	}
	token, err := dec.Token()
	if err != nil {
		return nil, false
	}
	switch token {
	case json.Delim('{'):
		obj := bridgeFields{}
		for dec.More() {
			k, err := dec.Token()
			name, ok := k.(string)
			if err != nil || !ok {
				return nil, false
			}
			if _, exists := obj[name]; exists {
				return nil, false
			}
			value, ok := readBridgeValue(dec, depth+1)
			if !ok {
				return nil, false
			}
			obj[name] = value
		}
		end, err := dec.Token()
		return obj, err == nil && end == json.Delim('}')
	case json.Delim('['):
		array := []any{}
		for dec.More() {
			value, ok := readBridgeValue(dec, depth+1)
			if !ok {
				return nil, false
			}
			array = append(array, value)
		}
		end, err := dec.Token()
		return array, err == nil && end == json.Delim(']')
	default:
		return token, true
	}
}

func (f bridgeFields) schema3() bool {
	if !f.integer("schema_version", 3, 3) {
		return false
	}
	for _, legacy := range []string{"connection_id", "pc_runtime_id", "request_id", "user_request_id", "control_revision", "expected_control_revision", "pairing_id"} {
		if _, exists := f[legacy]; exists {
			return false
		}
	}
	return true
}

func (f bridgeFields) object(key string) bridgeFields {
	v, _ := f[key].(bridgeFields)
	return v
}

func (f bridgeFields) text(key string, min, max int) bool {
	v, ok := f[key].(string)
	return ok && len(v) >= min && len(v) <= max
}

func (f bridgeFields) oneOf(key string, values ...string) bool {
	v, ok := f[key].(string)
	return ok && slices.Contains(values, v)
}

func (f bridgeFields) integer(key string, min, max int64) bool {
	n, ok := f[key].(json.Number)
	if !ok {
		return false
	}
	v, err := n.Int64()
	return err == nil && v >= min && v <= max
}

func (f bridgeFields) isNull(key string) bool {
	v, exists := f[key]
	return exists && v == nil
}

func (f bridgeFields) timestamp(key string) bool {
	v, ok := f[key].(string)
	if !ok {
		return false
	}
	_, err := time.Parse(time.RFC3339Nano, v)
	return err == nil
}

func validBridgeReport(report bridgeFields) bool {
	conn := report.object("connection")
	retry := conn.object("retry")
	if !conn.oneOf("state", "idle", "connecting", "connected", "disconnecting") ||
		!retry.integer("used", 0, 5) || !retry.integer("max", 5, 5) ||
		!(retry.isNull("next_retry_at") || retry.timestamp("next_retry_at")) {
		return false
	}
	fuse := report.object("fuse")
	if !fuse.oneOf("state", "mounting", "mount_ready", "cleaning", "retry_wait", "blocked", "stopped") ||
		!fuse.text("mount_path", 0, 4096) || !fuse.integer("retry_count", 0, math.MaxInt64) ||
		!(fuse.isNull("next_retry_at") || fuse.timestamp("next_retry_at")) {
		return false
	}
	config := report.object("config")
	if !config.oneOf("state", "pending", "applied", "failed") {
		return false
	}
	if !config.isNull("applied_revision") || config.oneOf("state", "applied") {
		rev := config.object("applied_revision")
		if !rev.text("pc_service_version", 1, 128) || !rev.text("box_service_version", 1, 128) ||
			!rev.integer("sequence", 0, math.MaxInt64) {
			return false
		}
	}
	audit := report.object("audit")
	if !audit.oneOf("state", "healthy", "degraded") || !audit.integer("write_failures", 0, math.MaxInt64) {
		return false
	}
	if report.isNull("last_error") {
		return true
	}
	problem := report.object("last_error")
	return problem.oneOf("source", "pc", "box") && problem.oneOf("stage", "connection", "config", "mount", "control", "audit") &&
		problem.integer("error_code", 1, math.MaxInt64) && problem.text("msg", 0, 1024) && problem.timestamp("occurred_at")
}
