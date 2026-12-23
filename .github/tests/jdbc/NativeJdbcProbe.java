import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Driver;
import java.sql.DriverManager;
import java.util.Arrays;
import java.util.zip.ZipFile;

/** Verifies the packaged JDBC provider with a fresh native extraction directory. */
class NativeJdbcProbe {
    public static void main(String[] args) throws Exception {
        String kind = args[0];
        Path artifact = Path.of(args[1]).toRealPath();
        String nativeEntry = args[2];
        Path work = Files.createTempDirectory("mysqldriver-jdbc-");
        Path natives = Files.createDirectory(work.resolve("native"));
        Path database = work.resolve("votes.db");
        work.toFile().deleteOnExit();
        natives.toFile().deleteOnExit();
        database.toFile().deleteOnExit();
        System.setProperty("org.sqlite.tmpdir", natives.toString());

        if (kind.equals("plugin")) {
            verifyDriver("jdbc:mysql://localhost/test", "com.mysql.cj.jdbc.Driver", artifact);
            verifyDriver("jdbc:mariadb://localhost/test", "org.mariadb.jdbc.Driver", artifact);
            verifyDriver("jdbc:postgresql://localhost/test", "org.postgresql.Driver", artifact);
        } else if (!kind.equals("sqlite")) {
            throw new IllegalArgumentException("Unknown provider kind " + kind);
        }
        String url = "jdbc:sqlite:" + database;
        verifyDriver(url, "org.sqlite.JDBC", artifact);
        try (var files = Files.list(natives)) {
            if (files.findAny().isPresent()) {
                throw new AssertionError("JDBC service discovery extracted SQLite before the first connection");
            }
        }

        try (var connection = DriverManager.getConnection(url); var sql = connection.createStatement()) {
            connection.setAutoCommit(false);
            sql.executeUpdate("CREATE TABLE votes (id INTEGER PRIMARY KEY)");
            sql.executeUpdate("INSERT INTO votes VALUES (1)");
            connection.commit();
            sql.executeUpdate("INSERT INTO votes VALUES (2)");
            connection.rollback();
        }
        try (var connection = DriverManager.getConnection(url); var sql = connection.createStatement();
             var rows = sql.executeQuery("SELECT id, sqlite_version() FROM votes ORDER BY id")) {
            if (!rows.next() || rows.getInt(1) != 1) throw new AssertionError("Committed vote missing");
            System.out.println("Reopened SQLite " + rows.getString(2) + " on "
                    + System.getProperty("os.name") + " " + System.getProperty("os.arch"));
            if (rows.next()) throw new AssertionError("Rolled back vote persisted");
        }

        String nativeName = Path.of(nativeEntry).getFileName().toString();
        try (var jar = new ZipFile(artifact.toFile()); var files = Files.list(natives)) {
            var binaries = files.filter(file -> file.getFileName().toString().endsWith("-" + nativeName)).toList();
            if (binaries.size() != 1) throw new AssertionError("Missing or ambiguous extracted native: " + binaries);
            try (var packaged = jar.getInputStream(jar.getEntry(nativeEntry))) {
                if (!Arrays.equals(packaged.readAllBytes(), Files.readAllBytes(binaries.get(0)))) {
                    throw new AssertionError("Extracted SQLite binary differs from " + nativeEntry);
                }
            }
        }
        System.out.println("Loaded packaged " + nativeEntry + " from " + artifact.getFileName());
    }

    private static void verifyDriver(String url, String expected, Path artifact) throws Exception {
        Driver driver = DriverManager.getDriver(url);
        Path source = Path.of(driver.getClass().getProtectionDomain().getCodeSource().getLocation().toURI());
        if (!driver.getClass().getName().equals(expected) || !Files.isSameFile(artifact, source)) {
            throw new AssertionError("Unexpected provider for " + url + ": " + driver.getClass() + " from " + source);
        }
    }
}
