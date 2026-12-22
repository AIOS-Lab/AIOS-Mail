/* Agent Mail. Codex·逸影 2026-12-16. Private stdin/stdout transport; no network listener. */
'use strict';
const readline = require('node:readline');
const { ImapFlow } = require('imapflow');
const SMTPConnection = require('nodemailer/lib/smtp-connection');

function failure(error, stage) {
    const auth = error.authenticationFailed || error.code === 'EAUTH' || error.responseCode === 526;
    const network = ['ECONNRESET', 'EPIPE', 'ETIMEDOUT', 'ETIMEOUT', 'ECONNREFUSED',
        'ESOCKET', 'ENOTFOUND', 'EAI_AGAIN', 'NoConnection', 'ConnectionClosed'].includes(error.code);
    const result = {ok: false, stage, error: auth ? 'authentication_rejected' :
        network ? 'disconnected' : 'protocol_error'};
    if (Number.isInteger(error.responseCode)) result.smtp_code = error.responseCode;
    if (/^5\.7\.\d+$/.test(error.serverResponseCode || '')) result.enhanced = error.serverResponseCode;
    if (error.responseCode === 526) {
        const m = /\bAuthentication failure\[(\d{1,3})\]/i.exec(error.response || '');
        if (m) result.detail_code = m[1];
    }
    return result;
}

const options = {secure: true, logger: false, debug: false, tls: {rejectUnauthorized: true},
    connectionTimeout: 18000, greetingTimeout: 18000, socketTimeout: 30000};
const reply = obj => new Promise(resolve => process.stdout.write(JSON.stringify(obj) + '\n', resolve));
async function main() {
    const input = readline.createInterface({input: process.stdin, terminal: false, crlfDelay: Infinity});
    let client, protocol, stage = 'start', closed = false;
    try {
        for await (const line of input) {
            const req = JSON.parse(line);
            if (req.op === 'close') break;
            if (!client) {
                protocol = req.protocol;
                const auth = {user: req.account, pass: req.password};
                stage = 'connect';
                if (protocol === 'imap') {
                    client = new ImapFlow({...options, host: process.env.AGENT_MAIL_IMAP_HOST || 'imap.example.com', port: Number(process.env.AGENT_MAIL_IMAP_PORT || 993),
                        auth, disableAutoIdle: true, socketTimeout: 300000, clientInfo: {name: 'Agent Mail'}});
                    client.on('error', () => { closed = true; });
                    client.on('close', () => { closed = true; });
                    await client.connect();
                    stage = 'open_inbox';
                    const box = await client.mailboxOpen('INBOX', {readOnly: true});
                    if (!box.readOnly || !box.uidValidity) throw new Error();
                    await reply({ok:true, gen:String(box.uidValidity), idle:client.capabilities.has('IDLE')});
                } else if (protocol === 'smtp') {
                    client = new SMTPConnection({...options, host: process.env.AGENT_MAIL_SMTP_HOST || 'smtp.example.com', port: Number(process.env.AGENT_MAIL_SMTP_PORT || 465)});
                    client.on('error', () => { closed = true; });
                    client.on('end', () => { closed = true; });
                    await new Promise((resolve, reject) => {
                        client.once('error', reject);
                        client.connect(err => err ? reject(err) : resolve());
                    });
                    stage = 'login';
                    await new Promise((resolve, reject) => client.login(auth, err => err ? reject(err) : resolve()));
                    await reply({ok:true, dsn:client._supportedExtensions.includes('DSN')});
                } else throw new Error();
                continue;
            }
            stage = req.op;
            if (closed) throw Object.assign(new Error(), {code:'ConnectionClosed'});
            if (req.op === 'refresh') {
                // Explicitly reselect; a long-lived selected mailbox can have stale
                // EXISTS/UIDNEXT state, and mailboxOpen may reuse the current box.
                await client.mailboxClose();
                const box = await client.mailboxOpen('INBOX', {readOnly: false});
                if (!box.readOnly || !box.uidValidity) throw new Error();
                await reply({ok:true, gen:String(box.uidValidity)});
            } else if (req.op === 'search') {
                const ids = await client.search(req.query, {uid:true});
                if (!Array.isArray(ids)) throw new Error();
                await reply({ok:true, ids});
            } else if (req.op === 'fetch') {
                const query = req.full ? {source:{start:0, maxLength:41943041}} : {headers:true};
                const msg = await client.fetchOne(String(req.uid), {...query, uid:true, flags:true}, {uid:true});
                if (!msg) {
                    await reply({ok:true, missing:true});
                    continue;
                }
                const raw = req.full ? msg.source : msg.headers;
                if (msg.uid !== req.uid || !Buffer.isBuffer(raw)) throw new Error();
                await reply({ok:true, seen:msg.flags.has('\\Seen'), raw:raw.toString('base64')});
            } else if (req.op === 'mark_read') {
                if (!Number.isInteger(Number(req.uid)) || Number(req.uid) <= 0) throw new Error();
                await client.messageFlagsAdd(String(req.uid), ['\\Seen'], {uid:true});
                await reply({ok:true, uid:Number(req.uid), seen:true});
            } else if (req.op === 'send') {
                const env = {from:req.sender, to:[req.to]};
                if (req.dsn) env.dsn = {return:'headers', notify:['success','failure','delay']};
                const info = await new Promise((resolve, reject) =>
                    client.send(env, Buffer.from(req.raw,'base64'), (err, data) => err ? reject(err) : resolve(data)));
                await reply({ok:true, accepted:info.accepted.length === 1});
            } else throw new Error();
        }
    } catch (e) {
        const info = failure(e, stage);
        if (info.error === 'authentication_rejected') info.stage = 'login';
        await reply(info);
    } finally {
        if (client) client.close();
        input.close();
    }
}
main().then(() => process.exit(0), () => process.exit(1));
