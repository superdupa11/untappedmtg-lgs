-- What each custom role can open and change in each area (Tududi 493,
-- app/API/handlers/permissions.py). An area with no row is at its lowest level, so a new feature
-- starts hidden. The Admin (1) and Player (2) roles never have rows here.
CREATE TABLE RolePermissions (
    RoleID integer NOT NULL,
    Area varchar(40) NOT NULL,
    AccessLevel varchar(10) NOT NULL,
    CONSTRAINT pk_rolepermissions PRIMARY KEY (RoleID, Area),
    CONSTRAINT fk_rolepermissions_roles FOREIGN KEY (RoleID) REFERENCES Roles (RoleID) ON DELETE CASCADE,
    CONSTRAINT ck_rolepermissions_accesslevel CHECK (AccessLevel IN ('view', 'edit')),
    CONSTRAINT ck_rolepermissions_custom CHECK (RoleID > 2)
);
