/*
 * ATEN AST2100 Decoder wrapper for modern noVNC
 * Wraps the AST2100 DCT decoder to match noVNC's decoder interface.
 */

import * as Log from '../../util/logging.js';
import Ast2100Decoder from './ast2100.js';

export default class AtenAst2100DecoderWrapper {
    constructor() {
        this._atenLen = -1;
        this._decoder = null;
        this.painted = false;
        this.fullFrame = false;
        this.screenOff = false;
    }

    decodeRect(x, y, width, height, sock, display, depth) {
        // Phase 1: Read ATEN header
        if (this._atenLen === -1) {
            this.painted = false;
            this.fullFrame = false;
            this.screenOff = false;
            if (sock.rQwait("ATEN_AST2100 header", 8)) { return false; }
            sock.rQshift32(); // mysteryFlag
            this._atenLen = sock.rQshift32();
        }

        // Screen off: -640x-480 as uint16
        if (width === 64896 && height === 65056) {
            Log.Debug('ATEN AST2100: screen is off.');
            if (this._atenLen > 0) {
                if (sock.rQwait("ATEN_AST2100 skip", this._atenLen)) { return false; }
                sock.rQshiftBytes(this._atenLen);
            }
            this._atenLen = -1;
            this.screenOff = true;
            return true;
        }

        if (this._atenLen === 0) {
            Log.Warn('ATEN AST2100: data length is zero but screen not off.');
            this._atenLen = -1;
            return true;
        }

        // Read all the frame data
        if (sock.rQwait("ATEN_AST2100 data", this._atenLen)) { return false; }
        const data = sock.rQshiftBytes(this._atenLen);
        this._atenLen = -1;

        // AST2100 emits aligned 8x8 tiles, including for 4:2:2. Only a successfully
        // decoded update covering every visible tile can establish the first frame.
        if (!width || !height || width > 8192 || height > 8192) {
            throw new Error("Invalid ATEN video dimensions");
        }
        this._columns = Math.ceil(width / 8);
        this._remaining = this._columns * Math.ceil(height / 8);
        this._seen = new Uint8Array(this._remaining);
        if (!this._decoder) {
            this._decoder = new Ast2100Decoder(width, height, (bx, by, bw, bh, buf) => {
                display.blitImage(bx, by, bw, bh, buf, 0);
                this.painted = true;
                const col = bx / 8;
                const index = by / 8 * this._columns + col;
                if (col < this._columns && this._seen[index] === 0) {
                    this._seen[index] = 1;
                    this._remaining--;
                }
            });
        }

        // RFB may have already resized the display before decodeRect.
        this._decoder.setSize(width, height);
        if (display.width !== width || display.height !== height) {
            Log.Debug("ATEN_AST2100 resize desktop to " + width + "x" + height);
            display.resize(width, height);
        }

        try {
            this._decoder.decode(data);
            this.fullFrame = this._remaining === 0;
        } catch (e) {
            Log.Error("ATEN AST2100 decode error: " + e);
        }

        return true;
    }
}
