package main

import (
	"bufio"
	"crypto/rand"
	"crypto/rsa"
	"crypto/sha1"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"encoding/pem"
	"flag"
	"fmt"
	"io"
	"log"
	"math/big"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime/debug"
	"strings"
	"sync"
	"syscall"
	"time"
)

const (
	wsGUID          = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
	ggAuthToken     = "sonar-standalone-local-token"
	createNoWin     = 0x08000000
	certCommonName  = "SteelSeries ApS"
	localizationDir = `C:\Program Files\SteelSeries\GG\localization`
)

type wsClient struct {
	conn net.Conn
	mu   sync.Mutex
}

func (c *wsClient) sendText(payload []byte) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	var hdr []byte
	n := len(payload)
	if n < 126 {
		hdr = []byte{0x81, byte(n)}
	} else if n < 65536 {
		hdr = make([]byte, 4)
		hdr[0] = 0x81
		hdr[1] = 126
		binary.BigEndian.PutUint16(hdr[2:], uint16(n))
	} else {
		hdr = make([]byte, 10)
		hdr[0] = 0x81
		hdr[1] = 127
		binary.BigEndian.PutUint64(hdr[2:], uint64(n))
	}
	if _, err := c.conn.Write(hdr); err != nil {
		return err
	}
	_, err := c.conn.Write(payload)
	return err
}

func (c *wsClient) sendPong(payload []byte) error {
	c.mu.Lock()
	defer c.mu.Unlock()
	if len(payload) > 125 {
		payload = payload[:125]
	}
	frame := make([]byte, 2+len(payload))
	frame[0] = 0x8A
	frame[1] = byte(len(payload))
	copy(frame[2:], payload)
	_, err := c.conn.Write(frame)
	return err
}

func wsReadFrame(r *bufio.Reader) (byte, []byte, error) {
	hdr := make([]byte, 2)
	if _, err := io.ReadFull(r, hdr); err != nil {
		return 0, nil, err
	}
	opcode := hdr[0] & 0x0F
	masked := (hdr[1] & 0x80) != 0
	length := uint64(hdr[1] & 0x7F)
	switch length {
	case 126:
		ext := make([]byte, 2)
		if _, err := io.ReadFull(r, ext); err != nil {
			return 0, nil, err
		}
		length = uint64(binary.BigEndian.Uint16(ext))
	case 127:
		ext := make([]byte, 8)
		if _, err := io.ReadFull(r, ext); err != nil {
			return 0, nil, err
		}
		length = binary.BigEndian.Uint64(ext)
	}
	if length > 16*1024*1024 {
		return 0, nil, fmt.Errorf("ws frame too large: %d", length)
	}
	var mask [4]byte
	if masked {
		if _, err := io.ReadFull(r, mask[:]); err != nil {
			return 0, nil, err
		}
	}
	data := make([]byte, length)
	if _, err := io.ReadFull(r, data); err != nil {
		return 0, nil, err
	}
	if masked {
		for i := range data {
			data[i] ^= mask[i&3]
		}
	}
	return opcode, data, nil
}

func upgradeWS(w http.ResponseWriter, r *http.Request) (*wsClient, *bufio.Reader, error) {
	key := r.Header.Get("Sec-WebSocket-Key")
	if key == "" {
		http.Error(w, "missing Sec-WebSocket-Key", http.StatusBadRequest)
		return nil, nil, fmt.Errorf("missing key")
	}
	hj, ok := w.(http.Hijacker)
	if !ok {
		http.Error(w, "hijack unsupported", http.StatusInternalServerError)
		return nil, nil, fmt.Errorf("hijack unsupported")
	}
	sum := sha1.Sum([]byte(key + wsGUID))
	accept := base64.StdEncoding.EncodeToString(sum[:])

	conn, brw, err := hj.Hijack()
	if err != nil {
		return nil, nil, err
	}
	resp := "HTTP/1.1 101 Switching Protocols\r\n" +
		"Upgrade: websocket\r\n" +
		"Connection: Upgrade\r\n" +
		"Sec-WebSocket-Accept: " + accept + "\r\n\r\n"
	if _, err := brw.WriteString(resp); err != nil {
		_ = conn.Close()
		return nil, nil, err
	}
	if err := brw.Flush(); err != nil {
		_ = conn.Close()
		return nil, nil, err
	}
	return &wsClient{conn: conn}, brw.Reader, nil
}

type Host struct {
	sonarExe   string
	clientExe  string
	sonarData  string
	uiPort     int
	ggVersion  string
	locale     string
	baseDir    string
	certDir    string
	certFile   string
	keyFile    string
	coreProps  string
	profileDir string
	certText   string
	tlsCert    tls.Certificate

	ggPort int
	wsPort int

	mu             sync.Mutex
	sonarURL       string
	sonarReady     bool
	sonarCmd       *exec.Cmd
	sonarPID       int
	sonarConflict  bool
	clientCmd      *exec.Cmd
	lastStatus     map[string]any
	telemetryCount int64
	settings       map[string]any
	startedAt      time.Time

	wsClientsMu sync.Mutex
	wsClients   map[*wsClient]struct{}

	readyCh chan struct{}
	stopCh  chan struct{}
	stopOne sync.Once

	ggSrv *http.Server
	wsSrv *http.Server
	uiSrv *http.Server
	tray  *trayController
}

func newHost(baseDir, sonarExe, clientExe, sonarData string, uiPort int, ggVersion, locale string) *Host {
	certDir := filepath.Join(baseDir, "certs")
	return &Host{
		sonarExe:   sonarExe,
		clientExe:  clientExe,
		sonarData:  sonarData,
		uiPort:     uiPort,
		ggVersion:  ggVersion,
		locale:     locale,
		baseDir:    baseDir,
		certDir:    certDir,
		certFile:   filepath.Join(certDir, "gg_cert.pem"),
		keyFile:    filepath.Join(certDir, "gg_key.pem"),
		coreProps:  filepath.Join(certDir, "coreProps.json"),
		profileDir: filepath.Join(certDir, "ggclient-profile"),
		lastStatus: map[string]any{},
		settings: map[string]any{
			"locale":                      locale,
			"enableAutomaticGameScanning": false,
			"shouldAutoStart":             false,
			"overlayEnabled":              false,
			"personalizationEnabled":      false,
			"betaUpdatesEnabled":          false,
			"loadoutsEligible":            false,
		},
		startedAt: time.Now(),
		wsClients: make(map[*wsClient]struct{}),
		readyCh:   make(chan struct{}),
		stopCh:    make(chan struct{}),
	}
}

func (h *Host) ensureTLSCert() error {
	if err := os.MkdirAll(h.certDir, 0o755); err != nil {
		return err
	}
	if _, err1 := os.Stat(h.certFile); err1 == nil {
		if _, err2 := os.Stat(h.keyFile); err2 == nil {
			certBytes, err := os.ReadFile(h.certFile)
			if err == nil {
				tlsCert, err := tls.LoadX509KeyPair(h.certFile, h.keyFile)
				if err == nil && len(tlsCert.Certificate) > 0 {
					if leaf, err := x509.ParseCertificate(tlsCert.Certificate[0]); err == nil &&
						leaf.Subject.CommonName == certCommonName &&
						leaf.Issuer.CommonName == certCommonName {
						h.certText = string(certBytes)
						h.tlsCert = tlsCert
						return nil
					}
					log.Printf("[*] Existing TLS cert CN != %q; regenerating...", certCommonName)
				}
			}
		}
	}

	priv, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		return err
	}
	serial, err := rand.Int(rand.Reader, new(big.Int).Lsh(big.NewInt(1), 128))
	if err != nil {
		return err
	}
	tmpl := &x509.Certificate{
		SerialNumber: serial,
		Subject: pkix.Name{
			CommonName:   certCommonName,
			Organization: []string{certCommonName},
		},
		NotBefore:             time.Now().Add(-time.Hour),
		NotAfter:              time.Now().AddDate(10, 0, 0),
		KeyUsage:              x509.KeyUsageKeyEncipherment | x509.KeyUsageDigitalSignature | x509.KeyUsageCertSign,
		ExtKeyUsage:           []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
		DNSNames:              []string{"localhost"},
		IPAddresses:           []net.IP{net.ParseIP("127.0.0.1")},
		IsCA:                  true,
		BasicConstraintsValid: true,
	}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, &priv.PublicKey, priv)
	if err != nil {
		return err
	}
	certPEM := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der})
	keyPEM := pem.EncodeToMemory(&pem.Block{Type: "RSA PRIVATE KEY", Bytes: x509.MarshalPKCS1PrivateKey(priv)})
	if err := os.WriteFile(h.certFile, certPEM, 0o600); err != nil {
		return err
	}
	if err := os.WriteFile(h.keyFile, keyPEM, 0o600); err != nil {
		return err
	}
	tlsCert, err := tls.X509KeyPair(certPEM, keyPEM)
	if err != nil {
		return err
	}
	h.certText = string(certPEM)
	h.tlsCert = tlsCert
	return nil
}

func (h *Host) writeCoreProps() error {
	if err := os.MkdirAll(h.certDir, 0o755); err != nil {
		return err
	}
	data := map[string]string{
		"encryptedAddress":   fmt.Sprintf("127.0.0.1:%d", h.ggPort),
		"ggEncryptedAddress": fmt.Sprintf("127.0.0.1:%d", h.ggPort),
		"address":            fmt.Sprintf("127.0.0.1:%d", h.uiPort),
	}
	b, _ := json.Marshal(data)
	return os.WriteFile(h.coreProps, b, 0o644)
}

func disabledSubApp(name string) map[string]any {
	return map[string]any{
		"name":                   name,
		"isEnabled":              false,
		"isWindowsSupported":     true,
		"toggleViaSettings":      false,
		"autoStart":              false,
		"isBrowserViewSupported": false,
		"isReady":                false,
		"isRunning":              false,
		"exitCode":               0,
		"metadata": map[string]string{
			"encryptedWebServerAddress": "",
			"webServerAddress":          "",
			"offlineFrontendAddress":    "",
			"onlineFrontendAddress":     "",
		},
		"secretMetadata": nil,
	}
}

func (h *Host) sonarMeta() (string, bool) {
	h.mu.Lock()
	defer h.mu.Unlock()
	return h.sonarURL, h.sonarReady && h.sonarURL != ""
}

func (h *Host) buildSubAppsPayload() map[string]any {
	sURL, sReady := h.sonarMeta()
	return map[string]any{
		"subApps": map[string]any{
			"sonar": map[string]any{
				"name":                   "sonar",
				"isEnabled":              true,
				"isWindowsSupported":     true,
				"toggleViaSettings":      true,
				"autoStart":              true,
				"isBrowserViewSupported": false,
				"isReady":                sReady,
				"isRunning":              sReady,
				"exitCode":               0,
				"metadata": map[string]string{
					"encryptedWebServerAddress": "",
					"webServerAddress":          sURL,
					"offlineFrontendAddress":    "",
					"onlineFrontendAddress":     "",
				},
				"secretMetadata": nil,
			},
			"engine":           disabledSubApp("engine"),
			"moments":          disabledSubApp("moments"),
			"threeDAT":         disabledSubApp("threeDAT"),
			"performanceCoach": map[string]any{
				"name":                   "performanceCoach",
				"isEnabled":              false,
				"isWindowsSupported":     true,
				"toggleViaSettings":      false,
				"autoStart":              false,
				"isBrowserViewSupported": false,
				"isReady":                false,
				"isRunning":              false,
				"exitCode":               0,
				"metadata":               nil,
				"secretMetadata":         nil,
			},
			"oldGG": map[string]any{
				"name":                   "oldGG",
				"isEnabled":              true,
				"isWindowsSupported":     true,
				"toggleViaSettings":      false,
				"autoStart":              true,
				"isBrowserViewSupported": false,
				"isReady":                true,
				"isRunning":              true,
				"exitCode":               0,
				"metadata": map[string]string{
					"encryptedWebServerAddress": fmt.Sprintf("127.0.0.1:%d", h.ggPort),
					"webServerAddress":          fmt.Sprintf("127.0.0.1:%d", h.uiPort),
					"offlineFrontendAddress":    "",
					"onlineFrontendAddress":     "",
				},
				"secretMetadata": map[string]string{
					"encryptedWebServerAddressCertText": h.certText,
				},
			},
		},
	}
}

func (h *Host) sonarReadyEvent(sURL string) []byte {
	msg := map[string]any{
		"event": "EVENT_SUB_APP_READY",
		"data": map[string]any{
			"subAppName": "sonar",
			"metadata": map[string]string{
				"encryptedWebServerAddress": "",
				"webServerAddress":          sURL,
				"offlineFrontendAddress":    "",
				"onlineFrontendAddress":     "",
			},
		},
	}
	b, _ := json.Marshal(msg)
	return b
}

func (h *Host) broadcastWS(raw []byte) {
	h.wsClientsMu.Lock()
	clients := make([]*wsClient, 0, len(h.wsClients))
	for c := range h.wsClients {
		clients = append(clients, c)
	}
	h.wsClientsMu.Unlock()

	var dead []*wsClient
	for _, c := range clients {
		if err := c.sendText(raw); err != nil {
			dead = append(dead, c)
		}
	}
	if len(dead) > 0 {
		h.wsClientsMu.Lock()
		for _, c := range dead {
			delete(h.wsClients, c)
			_ = c.conn.Close()
		}
		h.wsClientsMu.Unlock()
	}
}

func (h *Host) ggResponse(method, path string, body []byte) any {
	switch {
	case path == "/analytics/track":
		h.mu.Lock()
		h.telemetryCount++
		h.mu.Unlock()
		return map[string]any{}

	case strings.HasPrefix(path, "/subApps/register"):
		var payload struct {
			Metadata struct {
				WebServerAddress string `json:"webServerAddress"`
			} `json:"metadata"`
		}
		if err := json.Unmarshal(body, &payload); err == nil && payload.Metadata.WebServerAddress != "" {
			addr := strings.TrimRight(payload.Metadata.WebServerAddress, "/")
			h.mu.Lock()
			h.sonarURL = addr
			h.mu.Unlock()
			log.Printf("[+] Sonar registered at %s", addr)
		}
		return map[string]any{}

	case strings.HasPrefix(path, "/subApps/ready"):
		h.mu.Lock()
		h.sonarReady = true
		sURL := h.sonarURL
		ch := h.readyCh
		tray := h.tray
		h.mu.Unlock()
		select {
		case <-ch:
		default:
			close(ch)
		}
		log.Printf("[+] Sonar ready (url=%s)", sURL)
		if sURL != "" {
			h.broadcastWS(h.sonarReadyEvent(sURL))
		}
		if tray != nil {
			tray.requestTipUpdate()
		}
		return map[string]any{}

	case path == "/subApps":
		return h.buildSubAppsPayload()

	case path == "/subApps/status":
		_, sReady := h.sonarMeta()
		return map[string]any{
			"subApps": map[string]any{
				"sonar": map[string]any{"isRunning": sReady, "isReady": sReady},
			},
		}

	case path == "/user":
		return map[string]any{
			"user": map[string]any{
				"id":           1,
				"uuid":         "00000000-0000-0000-0000-000000000000",
				"name":         "Sonar",
				"username":     "Sonar",
				"email":        "",
				"loggedIn":     true,
				"loginSkipped": false,
			},
		}

	case path == "/locale":
		h.mu.Lock()
		loc := h.locale
		h.mu.Unlock()
		return map[string]any{"locale": map[string]any{"iso": loc}}

	case path == "/supported_locales":
		return map[string]any{
			"locales": []map[string]string{
				{"iso": "ru_RU", "language": "Русский"},
				{"iso": "en_US", "language": "English"},
				{"iso": "de", "language": "Deutsch"},
				{"iso": "es", "language": "Español"},
				{"iso": "fr", "language": "Français"},
				{"iso": "it", "language": "Italiano"},
				{"iso": "ja", "language": "日本語"},
				{"iso": "ko", "language": "한국어"},
				{"iso": "pl", "language": "Polski"},
				{"iso": "pt", "language": "Português"},
				{"iso": "pt_br", "language": "Português (Brasil)"},
				{"iso": "tr", "language": "Türkçe"},
				{"iso": "zh_hans", "language": "简体中文"},
				{"iso": "zh_hant", "language": "繁體中文"},
				{"iso": "zh_HK", "language": "繁體中文 (香港)"},
			},
		}

	case path == "/healthCheck":
		return map[string]any{"healthCheck": map[string]any{"status": true, "db_read": true}}

	case path == "/startup/allowed":
		return map[string]any{"allowed": true}

	case path == "/sideNav":
		return []any{}

	case strings.HasPrefix(path, "/sideNav/"):
		return map[string]any{}

	case path == "/settings":
		h.mu.Lock()
		if method == http.MethodPost && len(body) > 0 {
			var kv map[string]any
			if err := json.Unmarshal(body, &kv); err == nil {
				if k, ok := kv["key"].(string); ok {
					h.settings[k] = kv["value"]
					if k == "locale" {
						if lv, ok := kv["value"].(string); ok && lv != "" {
							h.locale = lv
						}
					}
				}
			}
		}
		cp := make(map[string]any, len(h.settings))
		for k, v := range h.settings {
			cp[k] = v
		}
		h.mu.Unlock()
		return map[string]any{"settings": cp}

	case path == "/v1/loadouts/status":
		return map[string]any{"isEnabled": false}
	case path == "/v1/loadouts":
		return map[string]any{"loadouts": []any{}}
	case path == "/v1/loadouts/active":
		return map[string]any{}
	case path == "/activepromos":
		return map[string]any{"activePromos": []any{}}
	case path == "/snoozableAlerts":
		return map[string]any{"alerts": []any{}}
	case path == "/overlays":
		return map[string]any{"overlays": []any{}}
	case path == "/keyboardShortcuts":
		return map[string]any{"keyboardShortcuts": []any{}}
	case path == "/features":
		return map[string]any{}
	default:
		return map[string]any{}
	}
}

func (h *Host) handleClientWS(w http.ResponseWriter, r *http.Request) {
	c, br, err := upgradeWS(w, r)
	if err != nil {
		return
	}
	h.wsClientsMu.Lock()
	h.wsClients[c] = struct{}{}
	h.wsClientsMu.Unlock()
	defer func() {
		h.wsClientsMu.Lock()
		delete(h.wsClients, c)
		h.wsClientsMu.Unlock()
		_ = c.conn.Close()
	}()

	_ = c.sendText([]byte(`{"event":"EVENT_SOCKET_AUTHENTICATION_REQUESTED","data":{}}`))

	for {
		op, data, err := wsReadFrame(br)
		if err != nil || op == 0x8 {
			return
		}
		if op == 0x9 {
			if err := c.sendPong(data); err != nil {
				return
			}
		}
	}
}

func (h *Host) handleSonarWS(w http.ResponseWriter, r *http.Request) {
	c, br, err := upgradeWS(w, r)
	if err != nil {
		return
	}
	defer func() { _ = c.conn.Close() }()

	for {
		op, data, err := wsReadFrame(br)
		if err != nil || op == 0x8 {
			return
		}
		if op == 0x9 {
			if err := c.sendPong(data); err != nil {
				return
			}
			continue
		}
		if op == 0x1 {
			var msg map[string]any
			if err := json.Unmarshal(data, &msg); err == nil {
				if msg["event"] == "EVENT_SONAR_STATUS" {
					if d, ok := msg["data"].(map[string]any); ok {
						h.mu.Lock()
						h.lastStatus = d
						h.mu.Unlock()
					}
				}
			}
			h.broadcastWS(data)
		}
	}
}

func writeJSON(w http.ResponseWriter, code int, v any) {
	b, _ := json.Marshal(v)
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Access-Control-Allow-Origin", "*")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(code)
	_, _ = w.Write(b)
}

func (h *Host) serveLocaleFile(w http.ResponseWriter) {
	h.mu.Lock()
	loc := h.locale
	h.mu.Unlock()
	candidates := []string{
		filepath.Join(localizationDir, filepath.Base(loc)+".json"),
		filepath.Join(localizationDir, "ru_RU.json"),
		filepath.Join(localizationDir, "en_US.json"),
	}
	for _, p := range candidates {
		f, err := os.Open(p)
		if err != nil {
			continue
		}
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		w.Header().Set("Access-Control-Allow-Origin", "*")
		w.Header().Set("Cache-Control", "no-store")
		w.WriteHeader(http.StatusOK)
		_, _ = io.Copy(w, f)
		_ = f.Close()
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"locale": map[string]any{"iso": loc}})
}

func (h *Host) startGGStub() error {
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return err
	}
	h.ggPort = ln.Addr().(*net.TCPAddr).Port
	tlsLn := tls.NewListener(ln, &tls.Config{Certificates: []tls.Certificate{h.tlsCert}})

	mux := http.NewServeMux()
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if (r.URL.Path == "/sock" || r.URL.Path == "/ws") &&
			strings.EqualFold(r.Header.Get("Upgrade"), "websocket") {
			h.handleClientWS(w, r)
			return
		}
		if r.Method == http.MethodOptions {
			w.Header().Set("Access-Control-Allow-Origin", "*")
			w.Header().Set("Access-Control-Allow-Methods", "GET,POST,PUT,DELETE,PATCH,OPTIONS")
			w.Header().Set("Access-Control-Allow-Headers", "*")
			w.WriteHeader(http.StatusNoContent)
			return
		}
		if r.URL.Path == "/locale" && r.Method == http.MethodGet {
			h.serveLocaleFile(w)
			return
		}
		body, _ := io.ReadAll(r.Body)
		writeJSON(w, http.StatusOK, h.ggResponse(r.Method, r.URL.Path, body))
	})

	h.ggSrv = &http.Server{Handler: mux}
	go func() { _ = h.ggSrv.Serve(tlsLn) }()
	log.Printf("[*] GG stub (HTTPS+WSS /sock) on 127.0.0.1:%d", h.ggPort)
	return nil
}

func (h *Host) startWSStub() error {
	ln, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return err
	}
	h.wsPort = ln.Addr().(*net.TCPAddr).Port
	tlsLn := tls.NewListener(ln, &tls.Config{Certificates: []tls.Certificate{h.tlsCert}})

	mux := http.NewServeMux()
	mux.HandleFunc("/", h.handleSonarWS)
	h.wsSrv = &http.Server{Handler: mux}
	go func() { _ = h.wsSrv.Serve(tlsLn) }()
	log.Printf("[*] Sonar WS stub (WSS /ws) on 127.0.0.1:%d", h.wsPort)
	return nil
}

func (h *Host) startControlServer() error {
	ln, err := net.Listen("tcp", fmt.Sprintf("127.0.0.1:%d", h.uiPort))
	if err != nil {
		return err
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/api/status":
			h.mu.Lock()
			sURL := h.sonarURL
			sReady := h.sonarReady
			sPID := h.sonarPID
			tel := h.telemetryCount
			st := h.lastStatus
			uiRunning := h.clientCmd != nil && h.clientCmd.ProcessState == nil
			h.mu.Unlock()
			writeJSON(w, http.StatusOK, map[string]any{
				"alive":             sPID > 0,
				"ready":             sReady,
				"sonarPid":          sPID,
				"hostPid":           os.Getpid(),
				"sonarUrl":          sURL,
				"originalUiRunning": uiRunning,
				"uptimeSec":         int(time.Since(h.startedAt).Seconds()),
				"telemetryBlocked":  tel,
				"sonarStatus":       st,
			})
		case "/api/open-ui":
			if err := h.launchUI(); err != nil {
				writeJSON(w, http.StatusInternalServerError, map[string]any{"ok": false, "error": err.Error()})
				return
			}
			writeJSON(w, http.StatusOK, map[string]any{"ok": true})
		case "/api/close-ui":
			h.closeUI()
			writeJSON(w, http.StatusOK, map[string]any{"ok": true})
		case "/api/restart":
			go h.restartSonarAsync()
			writeJSON(w, http.StatusOK, map[string]any{"ok": true})
		case "/api/quit":
			writeJSON(w, http.StatusOK, map[string]any{"ok": true})
			go h.shutdown()
		default:
			body, _ := io.ReadAll(r.Body)
			writeJSON(w, http.StatusOK, h.ggResponse(r.Method, r.URL.Path, body))
		}
	})
	h.uiSrv = &http.Server{Handler: mux}
	go func() { _ = h.uiSrv.Serve(ln) }()
	log.Printf("[+] Control API on http://127.0.0.1:%d", h.uiPort)
	return nil
}

func runHiddenPS(script string) {
	cmd := exec.Command("powershell", "-NoProfile", "-Command", script)
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: createNoWin}
	_ = cmd.Run()
}

func stopConflictingGG() {
	runHiddenPS("Get-Process -Name 'SteelSeriesGGClient','SteelSeriesGG','SteelSeriesGGEZ','SteelSeriesEngine','SteelSeriesPrism','SteelSeriesSonar','SteelSeriesCaptureSvc' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue")
	time.Sleep(1500 * time.Millisecond)
}

func stopGGClientProfile() {
	runHiddenPS("Get-CimInstance Win32_Process -Filter \"Name='SteelSeriesGGClient.exe'\" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -like '*ggclient-profile*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
}

func (h *Host) startSonar() error {
	if _, err := os.Stat(h.sonarExe); err != nil {
		return fmt.Errorf("SteelSeriesSonar.exe not found: %s", h.sonarExe)
	}
	if _, err := os.Stat(h.sonarData); err != nil {
		return fmt.Errorf("Sonar data dir not found: %s", h.sonarData)
	}

	h.mu.Lock()
	h.sonarReady = false
	h.sonarURL = ""
	h.sonarConflict = false
	h.readyCh = make(chan struct{})
	readyCh := h.readyCh
	h.mu.Unlock()

	cmd := exec.Command(h.sonarExe)
	cmd.Dir = filepath.Dir(h.sonarExe)
	cmd.SysProcAttr = &syscall.SysProcAttr{CreationFlags: createNoWin}
	cmd.Env = append(os.Environ(),
		fmt.Sprintf("GG_SERVER_ADDRESS=https://127.0.0.1:%d", h.ggPort),
		"GG_API_AUTH_TOKEN="+ggAuthToken,
		"GG_CERT_TEXT="+h.certText,
		"GG_VERSION="+h.ggVersion,
		fmt.Sprintf("GG_WS_ENDPOINT=wss://127.0.0.1:%d/ws", h.wsPort),
		"APP_DATA_PATH="+h.sonarData,
	)
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	cmd.Stderr = cmd.Stdout
	if err := cmd.Start(); err != nil {
		return err
	}

	h.mu.Lock()
	h.sonarCmd = cmd
	h.sonarPID = cmd.Process.Pid
	h.mu.Unlock()
	log.Printf("[*] Started SteelSeriesSonar.exe (pid=%d)", cmd.Process.Pid)

	go func(rc io.ReadCloser) {
		sc := bufio.NewScanner(rc)
		for sc.Scan() {
			line := sc.Text()
			if strings.Contains(line, "Another instance of SteelSeriesSonar.exe is already running") {
				h.mu.Lock()
				h.sonarConflict = true
				h.mu.Unlock()
			}
			if strings.Contains(line, "[EROR]") || strings.Contains(line, "[FATL]") || strings.Contains(line, "Sonar start complete") {
				log.Printf("[SONAR] %s", line)
			}
		}
	}(stdout)

	go func(c *exec.Cmd) {
		err := c.Wait()
		h.mu.Lock()
		conflict := h.sonarConflict
		var tray *trayController
		if h.sonarCmd == c {
			h.sonarPID = 0
			h.sonarReady = false
			tray = h.tray
		}
		h.mu.Unlock()
		if tray != nil {
			tray.requestTipUpdate()
		}
		select {
		case <-h.stopCh:
			return
		default:
		}
		if conflict {
			log.Printf("[!] Another SteelSeriesSonar.exe is already running; exiting.")
			h.shutdown()
			return
		}
		log.Printf("[!] SteelSeriesSonar.exe exited (%v); restarting in 2s...", err)
		time.Sleep(2 * time.Second)
		select {
		case <-h.stopCh:
			return
		default:
			_ = h.startSonar()
		}
	}(cmd)

	select {
	case <-readyCh:
		return nil
	case <-time.After(20 * time.Second):
		return fmt.Errorf("timed out waiting for SteelSeriesSonar.exe to become ready")
	}
}

func (h *Host) isUIRunning() bool {
	h.mu.Lock()
	defer h.mu.Unlock()
	return h.clientCmd != nil && h.clientCmd.ProcessState == nil
}

func (h *Host) restartSonarAsync() {
	h.stopSonar()
	time.Sleep(700 * time.Millisecond)
	if err := h.startSonar(); err != nil {
		log.Printf("[!] Sonar restart failed: %v", err)
	}
}

func (h *Host) stopSonar() {
	h.mu.Lock()
	cmd := h.sonarCmd
	h.sonarCmd = nil
	h.sonarPID = 0
	h.sonarReady = false
	tray := h.tray
	h.mu.Unlock()
	if tray != nil {
		tray.requestTipUpdate()
	}
	if cmd != nil && cmd.Process != nil {
		_ = cmd.Process.Kill()
		_, _ = cmd.Process.Wait()
	}
}

func (h *Host) launchUI() error {
	if _, err := os.Stat(h.clientExe); err != nil {
		return fmt.Errorf("SteelSeriesGGClient.exe not found: %s", h.clientExe)
	}
	h.mu.Lock()
	if h.clientCmd != nil && h.clientCmd.ProcessState == nil {
		h.mu.Unlock()
		return nil
	}
	h.mu.Unlock()

	if err := h.writeCoreProps(); err != nil {
		return err
	}
	if err := os.MkdirAll(h.profileDir, 0o755); err != nil {
		return err
	}
	cmd := exec.Command(
		h.clientExe,
		h.coreProps,
		"",
		"--user-data-dir="+h.profileDir,
	)
	cmd.Dir = filepath.Dir(h.clientExe)
	cmd.Env = append(os.Environ(),
		"GG_API_AUTH_TOKEN="+ggAuthToken,
		"CORE_PROPS="+h.coreProps,
	)
	if err := cmd.Start(); err != nil {
		return err
	}
	h.mu.Lock()
	h.clientCmd = cmd
	h.mu.Unlock()
	log.Printf("[*] Launched original SteelSeriesGGClient.exe (pid=%d)", cmd.Process.Pid)

	go func(c *exec.Cmd) {
		_ = c.Wait()
		stopGGClientProfile()
		h.mu.Lock()
		if h.clientCmd == c {
			h.clientCmd = nil
		}
		h.mu.Unlock()
		log.Printf("[+] Original UI closed — Electron purged")
	}(cmd)
	return nil
}

func (h *Host) closeUI() {
	h.mu.Lock()
	cmd := h.clientCmd
	h.clientCmd = nil
	h.mu.Unlock()
	if cmd != nil && cmd.Process != nil {
		_ = cmd.Process.Kill()
	}
	stopGGClientProfile()
}

func (h *Host) shutdown() {
	h.stopOne.Do(func() {
		log.Printf("[*] Shutting down sonar_host...")
		close(h.stopCh)
		h.closeUI()
		h.stopSonar()
		if h.ggSrv != nil {
			_ = h.ggSrv.Close()
		}
		if h.wsSrv != nil {
			_ = h.wsSrv.Close()
		}
		if h.uiSrv != nil {
			_ = h.uiSrv.Close()
		}
		if h.tray != nil {
			h.tray.stop()
		}
	})
}

func isRunning(port int) bool {
	c := http.Client{Timeout: 1200 * time.Millisecond}
	resp, err := c.Get(fmt.Sprintf("http://127.0.0.1:%d/api/status", port))
	if err != nil {
		return false
	}
	_ = resp.Body.Close()
	return resp.StatusCode == http.StatusOK
}

func triggerOpenUI(port int) error {
	c := http.Client{Timeout: 5 * time.Second}
	resp, err := c.Post(fmt.Sprintf("http://127.0.0.1:%d/api/open-ui", port), "application/json", nil)
	if err != nil {
		return err
	}
	_ = resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("open-ui returned HTTP %d", resp.StatusCode)
	}
	return nil
}

func main() {
	defaultData := filepath.Join(os.Getenv("ProgramData"), "SteelSeries", "GG", "apps", "sonar")
	exePath, _ := os.Executable()
	baseDir := filepath.Dir(exePath)

	sonarExe := flag.String("sonar-exe", `C:\Program Files\SteelSeries\GG\apps\sonar\SteelSeriesSonar.exe`, "Path to SteelSeriesSonar.exe")
	clientExe := flag.String("client-exe", `C:\Program Files\SteelSeries\GG\SteelSeriesGGClient.exe`, "Path to SteelSeriesGGClient.exe")
	sonarData := flag.String("sonar-data", defaultData, "Path to Sonar ProgramData dir")
	uiPort := flag.Int("port", 47319, "Control HTTP port")
	ggVersion := flag.String("gg-version", "126.0.0", "Reported GG version")
	locale := flag.String("locale", "ru_RU", "UI locale code")
	noUI := flag.Bool("no-ui", false, "Start headless without launching SteelSeriesGGClient")
	noTray := flag.Bool("no-tray", false, "Disable system tray icon")
	openOnly := flag.Bool("open-only", false, "Only open UI on already running host")
	killGG := flag.Bool("kill-gg", false, "Stop conflicting SteelSeries GG processes first")
	logFile := flag.String("log", "", "Optional log file path")
	flag.Parse()

	if *logFile != "" {
		if f, err := os.OpenFile(*logFile, os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o644); err == nil {
			defer f.Close()
			log.SetOutput(f)
		}
	}

	if isRunning(*uiPort) {
		if !*noUI {
			_ = triggerOpenUI(*uiPort)
		}
		return
	}
	if *openOnly {
		os.Exit(1)
	}
	if *killGG {
		stopConflictingGG()
	}

	h := newHost(baseDir, *sonarExe, *clientExe, *sonarData, *uiPort, *ggVersion, *locale)
	debug.SetGCPercent(10)
	debug.SetMemoryLimit(16 << 20)
	if err := h.ensureTLSCert(); err != nil {
		log.Fatalf("cert error: %v", err)
	}
	debug.FreeOSMemory()
	if err := h.startGGStub(); err != nil {
		log.Fatalf("gg stub error: %v", err)
	}
	if err := h.startWSStub(); err != nil {
		log.Fatalf("ws stub error: %v", err)
	}
	if err := h.writeCoreProps(); err != nil {
		log.Fatalf("coreProps error: %v", err)
	}
	if err := h.startControlServer(); err != nil {
		log.Fatalf("control server error: %v", err)
	}
	if !*noTray {
		tray := h.startTray()
		h.mu.Lock()
		h.tray = tray
		h.mu.Unlock()
	}
	if err := h.startSonar(); err != nil {
		log.Printf("[!] %v", err)
		h.shutdown()
		os.Exit(1)
	}
	debug.FreeOSMemory()
	if !*noUI {
		if err := h.launchUI(); err != nil {
			log.Printf("[!] UI launch failed: %v", err)
		}
	}
	<-h.stopCh
	if h.tray != nil {
		<-h.tray.done
	}
}
