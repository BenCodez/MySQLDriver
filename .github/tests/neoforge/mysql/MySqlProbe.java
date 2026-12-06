package com.bencodez.mysqldriver.tests.neoforge;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;

import net.neoforged.fml.common.Mod;

/** Installed only in the acceptance server to exercise a separate NeoForge consumer. */
@Mod("jdbcacceptance")
public final class MySqlProbe {
    public MySqlProbe() throws Exception {
        Class.forName("com.mysql.cj.jdbc.Driver", true, getClass().getClassLoader());
        String id = System.getenv("JDBC_PROBE_ID");
        String boot = System.getenv("JDBC_PROBE_BOOT");
        if ("1".equals(boot)) {
            try (Connection db = connect(); var schema = db.createStatement()) {
                schema.executeUpdate("CREATE TABLE IF NOT EXISTS mysqldriver_neoforge_probe "
                        + "(run_id CHAR(36), item INT, PRIMARY KEY (run_id, item)) ENGINE=InnoDB");
                db.setAutoCommit(false);
                try (var insert = db.prepareStatement(
                        "INSERT INTO mysqldriver_neoforge_probe (run_id, item) VALUES (?, ?)")) {
                    insert.setString(1, id);
                    insert.setInt(2, 1);
                    insert.executeUpdate();
                    db.commit();
                    insert.setInt(2, 2);
                    insert.executeUpdate();
                    db.rollback();
                }
            }
        }
        try (Connection db = connect(); var select = db.prepareStatement(
                "SELECT item FROM mysqldriver_neoforge_probe WHERE run_id = ? ORDER BY item")) {
            select.setString(1, id);
            try (var rows = select.executeQuery()) {
                if (!rows.next() || rows.getInt(1) != 1 || rows.next()) {
                    throw new IllegalStateException("Expected only the committed row after reconnect");
                }
            }
            System.out.println("NeoForge MySQL verified on boot " + boot + " for " + id
                    + " using " + db.getMetaData().getDatabaseProductName()
                    + " " + db.getMetaData().getDatabaseProductVersion());
        }
    }

    private static Connection connect() throws SQLException {
        return DriverManager.getConnection(System.getenv("MYSQL_TEST_URL"),
                System.getenv("MYSQL_TEST_USER"), System.getenv("MYSQL_TEST_PASSWORD"));
    }
}
