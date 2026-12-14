-- Lobster Book 广场付费演示所需的最小数据库结构（MySQL 8+）
-- 使用方式：
--   mysql -u root -p < schema.sql
-- 然后配置 LOBSTER_DB_HOST / PORT / USER / PASSWORD / NAME。
-- 生产环境请先修改/删除下面的演示激活码，并为应用创建最小权限账号。

CREATE DATABASE IF NOT EXISTS lobster_book
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE lobster_book;

CREATE TABLE IF NOT EXISTS activation_codes (
  code       VARCHAR(64) NOT NULL,
  book_id    INT         NOT NULL DEFAULT 0 COMMENT '0=任意书；其他值=仅对应书',
  used       TINYINT(1)  NOT NULL DEFAULT 0,
  used_at    DATETIME    NULL,
  created_at DATETIME    NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (code),
  KEY idx_activation_used (used)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 仅用于本地演示的激活码；部署前请删除或替换。
INSERT INTO activation_codes (code, book_id, used)
VALUES ('DEMO-CODE-0001', 0, 0)
ON DUPLICATE KEY UPDATE code = code;

-- 应用账号示例（请在 MySQL 中手动执行，替换为强密码）：
-- CREATE USER 'lobster'@'localhost' IDENTIFIED BY '<强密码>';
-- GRANT SELECT, UPDATE ON lobster_book.activation_codes TO 'lobster'@'localhost';