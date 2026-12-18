exports.handler = async function (_context, _event, callback) {
  const response = new Twilio.twiml.VoiceResponse();
  response.say('This call is being recorded.');
  response.dial().conference({
    record: 'record-from-start',
    startConferenceOnEnter: true,
    endConferenceOnExit: false,
    beep: 'onEnter',
    trim: 'do-not-trim'
  }, 'grokbot-bridge');
  return callback(null, response);
};
