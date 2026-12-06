import java.io.DataInputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.nio.file.Path;
import java.util.UUID;

import com.bencodez.votingplugin.proxy.VotingPluginWire;
import com.bencodez.votingplugin.proxy.security.SharedTransportEnvelopeAuthenticator;
import com.bencodez.votingplugin.proxy.security.SharedTransportEnvelopeAuthenticator.Domain;
import com.bencodez.votingplugin.proxy.security.SharedTransportEnvelopeAuthenticator.Mode;
import com.bencodez.votingplugin.simpleapi.encryption.EncryptionHandler;
import com.bencodez.votingplugin.simpleapi.servercomm.codec.JsonEnvelopeCodec;
import com.bencodez.votingplugin.simpleapi.servercomm.sockets.ClientHandler;

/** Sends local test votes through VotingPlugin's packaged proxy protocol. */
public final class SendVotes {
    public static void main(String[] args) throws Exception {
        Path config = Path.of(args[0]);
        var encryption = new EncryptionHandler("Acceptance", config.resolve("secretkey.key").toFile());
        var authenticator = SharedTransportEnvelopeAuthenticator.load(config.resolve("socket.key"), Mode.REQUIRED);
        var client = new ClientHandler("127.0.0.1", Integer.parseInt(args[1]), encryption);
        try (var replies = new ServerSocket(Integer.parseInt(args[2]), 10, InetAddress.getByName("127.0.0.1"))) {
            replies.setSoTimeout(20_000);
            for (int i = 4; i < args.length; i++) {
                var voteId = UUID.fromString(args[i]);
                var vote = VotingPluginWire.vote("SQLiteTest", args[3], "Acceptance",
                        System.currentTimeMillis(), false, true, "", voteId, false, false, 1, 1);
                var request = VotingPluginWire.requestVoteDeliveryAcknowledgement(vote);
                client.sendEnvelope(authenticator.sign(request, Domain.SOCKET_PROXY_BACKEND, "proxy", "backend"));
                while (true) {
                    try (var reply = replies.accept()) {
                        reply.setSoTimeout(5_000);
                        String raw = new DataInputStream(reply.getInputStream()).readUTF();
                        var envelope = JsonEnvelopeCodec.decode(encryption.decrypt(raw));
                        var verified = authenticator.verify(envelope, Domain.SOCKET_PROXY_BACKEND, "proxy");
                        if (!verified.accepted()) throw new IllegalStateException("Unauthenticated server reply");
                        var message = verified.envelope();
                        if (VotingPluginWire.SUB_VOTE_DELIVERY_ACK.equals(message.getSubChannel())
                                && args[i].equals(message.getFields().get(VotingPluginWire.K_VOTE_ID))) {
                            System.out.println("Server acknowledged " + voteId);
                            break;
                        }
                    }
                }
            }
        }
    }
}
