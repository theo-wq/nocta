// Nocta : module Open Stage Control (Mac)
// - recoit les commandes du Pi (/nocta/note, /nocta/cc) et les envoie en MIDI a Serato (port "serato")
// - renvoie au Pi ce que Serato publie en MIDI (etat des FX et des boucles) pour allumer les LEDs
// - laisse passer /ui/... vers l'ecran
var PI_HOST = '10.0.0.2'
var PI_PORT = 9000
var MIDI_PORT = 'serato'

function vals(args) {
    return args.map(function (a) { return (a && typeof a === 'object' && 'value' in a) ? a.value : a })
}

module.exports = {
    init: function () {
        console.log('[nocta] module charge, retour LEDs vers ' + PI_HOST + ':' + PI_PORT)
    },

    oscInFilter: function (data) {
        var address = data.address, host = data.host, port = data.port
        var v = vals(data.args)

        if (address === '/nocta/note' && v.length >= 3) {
            if (v[2] > 0 && (v[1] === 100 || v[1] === 101)) console.log('[roll] ' + v[1] + ' ' + Date.now())
            else if (v[2] > 0) console.log('[nocta] Pi -> note canal ' + v[0] + ' note ' + v[1] + ' -> MIDI ' + MIDI_PORT)
            send('midi', MIDI_PORT, '/note', v[0], v[1], v[2])
            return
        }
        if (address === '/nocta/cc' && v.length >= 3) {
            send('midi', MIDI_PORT, '/control', v[0], v[1], v[2])
            return
        }

        if (host === 'midi' && port === MIDI_PORT) {
            if (address === '/note' && v.length >= 3) {
                send(PI_HOST, PI_PORT, '/serato/note', {type: 'i', value: v[0]}, {type: 'i', value: v[1]}, {type: 'i', value: v[2]})
            } else if (address === '/control' && v.length >= 3) {
                send(PI_HOST, PI_PORT, '/serato/cc', {type: 'i', value: v[0]}, {type: 'i', value: v[1]}, {type: 'i', value: v[2]})
            }
        }
        return data
    }
}
